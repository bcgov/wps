"""
The FWI steps of an SFMS run.

An FWIGraph is the FWI equations one cadence calculates, each output feeding the inputs that read
it. An input is fed from one of three places:

- the same step, when an equation in the graph calculates it: ISI reads this step's FFMC
- the previous step, when an equation reads its own output: FFMC reads the last FFMC
- outside the graph, when no equation in it calculates it: hourly FWI reads the daily BUI

The equations run in dependency order, and the inputs fed from the previous step or from outside
are the graph's seeds. When the previous step's values are missing or need resetting, the
carried-forward indices are interpolated from station observations instead.

Daily runs calculate forward from yesterday's codes, or on April and May Mondays re-interpolate
them from station weather. Hourly runs calculate forward from the last hour's FFMC.
"""

import logging
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from functools import cached_property
from graphlib import TopologicalSorter

from wps_shared.db.models.sfms_run import SFMSRunLogJobName
from wps_shared.geospatial.wps_dataset import multi_wps_dataset_context
from wps_shared.run_type import RunType
from wps_shared.schemas.sfms import SFMSDaily, SFMSHourly
from wps_shared.sfms.raster_addresser import FWIParameter, S3Key
from wps_shared.utils.s3_client import S3Client

from wps_sfms.cadence import DAILY, HOURLY, Cadence
from wps_sfms.interpolation.field import build_dc_field, build_dmc_field, build_ffmc_field
from wps_sfms.processors.fwi import FWIProcessor
from wps_sfms.processors.fwi_calculators import (
    BUICalculator,
    DCCalculator,
    DMCCalculator,
    FFMCCalculator,
    FWICalculator,
    FWIFinalCalculator,
    HourlyFFMCCalculator,
    ISICalculator,
)
from wps_sfms.processors.idw import Interpolator
from wps_sfms.raster_inputs import FWIInputs
from wps_sfms.run_context import FWIKeys, SFMSRunContext, WeatherKeys
from wps_sfms.sfmsng_raster_addresser import SFMSNGRasterAddresser
from wps_sfms.weather_step import interpolate_raster

logger = logging.getLogger(__name__)

FFMC = FWIParameter.FFMC
DMC = FWIParameter.DMC
DC = FWIParameter.DC
ISI = FWIParameter.ISI
BUI = FWIParameter.BUI
FWI = FWIParameter.FWI

DAILY_INDEX_HOUR_UTC = 20
"""The hour daily indices are calculated for: an hour from then on reads that day's daily
indices, and an earlier hour reads the day before's."""


@dataclass(frozen=True)
class FWIGraph:
    """The FWI equations one cadence calculates, and the jobs they're tracked as."""

    cadence: Cadence
    equations: tuple[FWICalculator, ...]
    job_names: Mapping[FWIParameter, SFMSRunLogJobName]
    interpolation_job_names: Mapping[FWIParameter, SFMSRunLogJobName]
    """The job each carried-forward index is tracked as when interpolated from stations."""

    @cached_property
    def order(self) -> tuple[FWICalculator, ...]:
        """The equations, each after the equations that calculate its inputs."""
        by_output = {equation.fwi_param: equation for equation in self.equations}
        same_step_inputs = {
            equation.fwi_param: [
                param
                for param in equation.required_index_params
                if param in by_output and param != equation.fwi_param
            ]
            for equation in self.equations
        }
        return tuple(
            by_output[param] for param in TopologicalSorter(same_step_inputs).static_order()
        )

    @property
    def carried_forward(self) -> tuple[FWIParameter, ...]:
        """Indices whose equation reads their own value at the previous step."""
        return tuple(e.fwi_param for e in self.equations if e.fwi_param in e.required_index_params)

    @property
    def external_inputs(self) -> tuple[FWIParameter, ...]:
        """Indices the equations read that no equation in the graph calculates."""
        calculated = {equation.fwi_param for equation in self.equations}
        return tuple(
            dict.fromkeys(
                param
                for equation in self.equations
                for param in equation.required_index_params
                if param not in calculated
            )
        )


DAILY_FWI = FWIGraph(
    cadence=DAILY,
    equations=(
        FFMCCalculator(),
        DMCCalculator(),
        DCCalculator(),
        ISICalculator(),
        BUICalculator(),
        FWIFinalCalculator(),
    ),
    job_names={
        FFMC: SFMSRunLogJobName.FFMC_CALCULATION,
        DMC: SFMSRunLogJobName.DMC_CALCULATION,
        DC: SFMSRunLogJobName.DC_CALCULATION,
        ISI: SFMSRunLogJobName.ISI_CALCULATION,
        BUI: SFMSRunLogJobName.BUI_CALCULATION,
        FWI: SFMSRunLogJobName.FWI_CALCULATION,
    },
    interpolation_job_names={
        FFMC: SFMSRunLogJobName.FFMC_INTERPOLATION,
        DMC: SFMSRunLogJobName.DMC_INTERPOLATION,
        DC: SFMSRunLogJobName.DC_INTERPOLATION,
    },
)

HOURLY_FWI = FWIGraph(
    cadence=HOURLY,
    # BUI is fed from outside the graph: the daily run's
    equations=(HourlyFFMCCalculator(), ISICalculator(), FWIFinalCalculator()),
    job_names={
        FFMC: SFMSRunLogJobName.HOURLY_FFMC_CALCULATION,
        ISI: SFMSRunLogJobName.HOURLY_ISI_CALCULATION,
        FWI: SFMSRunLogJobName.HOURLY_FWI_CALCULATION,
    },
    interpolation_job_names={FFMC: SFMSRunLogJobName.HOURLY_FFMC_INTERPOLATION},
)

STATION_FIELDS = {FFMC: build_ffmc_field, DMC: build_dmc_field, DC: build_dc_field}
"""How each carried-forward index is built from station observations to interpolate it."""


def daily_index_datetime(when: datetime) -> datetime:
    """
    The daily run whose indices ``when`` reads: the same day's from 20:00 UTC, the day before's
    until then.
    """
    if when.hour >= DAILY_INDEX_HOUR_UTC:
        return when
    return DAILY.previous(when)


def seed_run_type(context: SFMSRunContext, graph: FWIGraph) -> RunType:
    """
    The run type of the rasters the run's graph starts from.

    The run starts from actual rasters when the previous step falls on its ``seed_actual_date``,
    and from forecasts otherwise: an actual run and the first forecast date start from actuals,
    later forecast dates from the forecast before them.

    :param context: The run's context
    :param graph: The graph the run calculates
    :return: Run type of the seed rasters
    """
    previous_step = graph.cadence.previous(context.datetime_to_process)
    if previous_step.date() == context.seed_actual_date:
        return RunType.ACTUAL
    return RunType.FORECAST


def seed_keys(
    graph: FWIGraph,
    datetime_to_process: datetime,
    raster_addresser: SFMSNGRasterAddresser,
    seed_run_type: RunType,
) -> FWIKeys:
    """
    The keys of a graph's seeds: the previous step's value of each index it carries forward, and
    the daily run's value of each input fed from outside it.

    :param graph: The graph being calculated
    :param datetime_to_process: UTC datetime being processed
    :param raster_addresser: Addresser naming the seed keys
    :param seed_run_type: Run type of the seed rasters
    :return: Keys of the seed rasters
    """
    previous_step = graph.cadence.previous(datetime_to_process)
    daily = daily_index_datetime(datetime_to_process)
    return {
        **{
            param: raster_addresser.get_index_key(
                previous_step, param, seed_run_type, graph.cadence
            )
            for param in graph.carried_forward
        },
        **{
            param: raster_addresser.get_index_key(daily, param, seed_run_type, DAILY)
            for param in graph.external_inputs
        },
    }


async def missing_seed_keys(
    graph: FWIGraph,
    datetime_to_process: datetime,
    raster_addresser: SFMSNGRasterAddresser,
    s3_client: S3Client,
    seed_run_type: RunType,
) -> list[str]:
    """
    Any of a graph's seed rasters of the seed run type that don't exist.

    :param graph: The graph being calculated
    :param datetime_to_process: UTC datetime being processed
    :param raster_addresser: Addresser naming the seed keys
    :param s3_client: Client the seeds are looked up with
    :param seed_run_type: Run type of the seed rasters
    :return: ``param=key`` for each missing seed, empty when all exist
    """
    seeds = seed_keys(graph, datetime_to_process, raster_addresser, seed_run_type)
    return await _missing(seeds, s3_client)


async def _missing(keys: FWIKeys, s3_client: S3Client) -> list[str]:
    """``param=key`` for each of the keys that doesn't exist."""
    return [
        f"{param.value}={key}"
        for param, key in keys.items()
        if not await s3_client.all_objects_exist(key)
    ]


async def calculate_fwi_index(
    context: SFMSRunContext,
    graph: FWIGraph,
    calculator: FWICalculator,
    weather_keys: WeatherKeys,
    index_keys: FWIKeys,
) -> S3Key:
    """
    Calculate one FWI index for the run's step as a tracked job.

    :param context: The run's context
    :param graph: The graph the index belongs to, which sets its cadence and job name
    :param calculator: Calculator for the index
    :param weather_keys: The step's weather rasters
    :param index_keys: The index rasters the calculator reads
    :return: Key of the index raster
    """
    fwi_param = calculator.fwi_param

    async def _calculate() -> FWIInputs:
        inputs = context.raster_addresser.get_fwi_inputs(
            context.datetime_to_process,
            fwi_param,
            context.run_type,
            weather_keys,
            index_keys,
            graph.cadence,
        )
        await FWIProcessor(context.datetime_to_process).calculate_index(
            context.s3_client, multi_wps_dataset_context, calculator, inputs
        )
        return inputs

    inputs = await context.track(graph.job_names[fwi_param], _calculate)
    context.manifest.record_raster_output(fwi_param, inputs.output_key)
    return inputs.output_key


async def calculate_indices(
    context: SFMSRunContext,
    graph: FWIGraph,
    weather_keys: WeatherKeys,
    seeds: FWIKeys,
    step_keys: FWIKeys | None = None,
) -> FWIKeys:
    """
    Calculate the graph's equations the step doesn't have the output of yet, in dependency order.

    Each equation reads this step's value of an input once the step has it, and the seed until
    then: FFMC reads the previous step's FFMC, and ISI then reads the FFMC just calculated.

    :param context: The run's context
    :param graph: The graph to calculate
    :param weather_keys: The step's weather rasters
    :param seeds: The rasters the graph starts from
    :param step_keys: Indices the step already has, e.g. interpolated from station weather
    :return: Keys of the step's indices
    """
    keys = dict(step_keys or {})
    for equation in graph.order:
        if equation.fwi_param in keys:
            continue
        index_keys = {
            param: keys[param] if param in keys else seeds[param]
            for param in equation.required_index_params
        }
        keys[equation.fwi_param] = await calculate_fwi_index(
            context, graph, equation, weather_keys, index_keys
        )
    return keys


async def step_is_complete(
    graph: FWIGraph,
    when: datetime,
    raster_addresser: SFMSNGRasterAddresser,
    s3_client: S3Client,
    run_type: RunType,
) -> bool:
    """
    Whether every index the graph calculates exists for a step.

    :param graph: The graph whose outputs are checked
    :param when: UTC datetime of the step
    :param raster_addresser: Addresser naming the index keys
    :param s3_client: Client the indices are looked up with
    :param run_type: Run type of the indices
    :return: True when all of the step's indices exist
    """
    return await s3_client.all_objects_exist(
        *(
            raster_addresser.get_index_key(when, equation.fwi_param, run_type, graph.cadence)
            for equation in graph.equations
        )
    )


async def checked_seeds(
    context: SFMSRunContext, graph: FWIGraph, params: Iterable[FWIParameter]
) -> FWIKeys | None:
    """
    The keys of the run's seeds for ``params``, recorded in its manifest, when they all exist.

    Missing seeds are recorded as a failure, and FWI is skipped: a run can legitimately start
    without seeds (season start, backfills) and still produces weather.

    :param context: The run's context
    :param graph: The graph the run calculates
    :param params: The seeds the run reads
    :return: Keys of the seeds, or None when any are missing
    """
    when = context.datetime_to_process
    run_seed_type = seed_run_type(context, graph)
    wanted = set(params)
    seeds = {
        param: key
        for param, key in seed_keys(graph, when, context.raster_addresser, run_seed_type).items()
        if param in wanted
    }
    missing = await _missing(seeds, context.s3_client)
    if missing:
        message = (
            f"Missing {run_seed_type.value} seed rasters for {graph.cadence.name} FWI at "
            f"{when.isoformat()}: {', '.join(missing)}"
        )
        # recorded so a run without FWI or FBP isn't reported as a success
        context.manifest.record_failure("fwi_seed_check", RuntimeError(message))
        logger.warning("Skipping FWI calculations because %s", message)
        return None
    context.manifest.record_seed_rasters(seeds)
    return seeds


async def calculate_fwi(
    context: SFMSRunContext, graph: FWIGraph, weather_keys: WeatherKeys
) -> FWIKeys | None:
    """
    Calculate a graph forward from its seeds.

    :param context: The run's context
    :param graph: The graph to calculate
    :param weather_keys: The step's weather rasters
    :return: Keys of the graph's index rasters, or None when seeds are missing
    """
    seeds = await checked_seeds(context, graph, graph.carried_forward + graph.external_inputs)
    if seeds is None:
        return None
    logger.info(
        "Calculating %s %s FWI from existing rasters for %s",
        context.run_type.value,
        graph.cadence.name,
        context.datetime_to_process.isoformat(),
    )
    return await calculate_indices(context, graph, weather_keys, seeds)


async def interpolate_fwi(
    context: SFMSRunContext,
    graph: FWIGraph,
    station_weather: list[SFMSDaily] | list[SFMSHourly],
    weather_keys: WeatherKeys,
) -> FWIKeys | None:
    """
    Reset the graph's carried-forward indices from station observations, then calculate the rest.

    Daily runs reset FFMC, DMC and DC this way on April and May Mondays. Hourly runs reset FFMC
    when there's no previous hour to calculate forward from.

    :param context: The run's context
    :param graph: The graph to calculate
    :param station_weather: The step's station observations
    :param weather_keys: The step's weather rasters
    :return: Keys of the graph's index rasters, or None when an input from outside it is missing
    """
    seeds = await checked_seeds(context, graph, graph.external_inputs)
    if seeds is None:
        return None
    logger.info(
        "Interpolating %s %s from station observations for %s",
        graph.cadence.name,
        ", ".join(param.value for param in graph.carried_forward),
        context.datetime_to_process.isoformat(),
    )
    mask_path = context.raster_addresser.get_mask_key()
    context.manifest.record_static_rasters({"mask": mask_path})

    interpolated: FWIKeys = {}
    for param in graph.carried_forward:
        interpolated[param] = await interpolate_raster(
            context,
            graph.interpolation_job_names[param],
            param,
            context.raster_addresser.get_index_key(
                context.datetime_to_process, param, context.run_type, graph.cadence
            ),
            Interpolator(mask_path, STATION_FIELDS[param](station_weather)),
        )
    return await calculate_indices(context, graph, weather_keys, seeds, step_keys=interpolated)
