"""
The FWI graphs: the FWI equations each cadence calculates, each output feeding the inputs that
read it.

An input is fed from one of three places:

- the same step, when an equation in the graph calculates it: ISI reads this step's FFMC
- the previous step, when an equation reads its own output: FFMC reads the last FFMC
- outside the graph, from another cadence's step in effect: hourly FWI reads the daily BUI

The equations run in dependency order. The inputs fed from the previous step or from outside the
graph are the step's seeds (``StepRasterKeys``). An index fed from its own previous value can
instead be reset from station observations, when there's no previous value or it needs
correcting.

A graph is a definition with no time in it. ``raster_keys_for`` gives the keys a step at a
given time reads and writes, so a job can check what exists before running anything;
``execute`` calculates the run's step. Which steps to run is the
job's: the hourly catch-up window, the forecast days in order.
"""

import logging
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from functools import cached_property
from graphlib import TopologicalSorter

from wps_shared.db.models.sfms_run import SFMSRunLogJobName
from wps_shared.geospatial.wps_dataset import multi_wps_dataset_context
from wps_shared.run_type import RunType
from wps_shared.schemas.sfms import SFMSStationWeather
from wps_shared.sfms.raster_addresser import FWIParameter, S3Key
from wps_shared.utils.s3_client import S3Client

from wps_sfms.cadence import DAILY_CADENCE, HOURLY_CADENCE, Cadence
from wps_sfms.interpolation.field import (
    ScalarField,
    build_dc_field,
    build_dmc_field,
    build_ffmc_field,
)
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


@dataclass(frozen=True)
class StationReset:
    """How an index is reset from station observations, instead of calculated forward."""

    job_name: SFMSRunLogJobName
    build_field: Callable[[Sequence[SFMSStationWeather]], ScalarField]


@dataclass(frozen=True)
class FWINode:
    """One equation in an FWI graph, and the job it's tracked as."""

    equation: FWICalculator
    job_name: SFMSRunLogJobName
    reset: StationReset | None = None
    """How the index is reset from stations: needed when it's calculated from its own previous
    value."""

    @property
    def fwi_param(self) -> FWIParameter:
        return self.equation.fwi_param

    @property
    def reads_previous_value(self) -> bool:
        """Whether the equation reads its own value at the previous step."""
        return self.fwi_param in self.equation.required_index_params


@dataclass(frozen=True)
class StepRasterKeys:
    """
    The keys of the rasters one step of a graph reads (its seeds) and writes (its outputs).
    Building it doesn't calculate anything, so jobs use it to check what exists before starting
    a run, e.g. which hours are already complete, or whether the daily BUI is there yet.
    """

    graph: "FWIGraph"
    target_datetime: datetime
    """UTC datetime of the step."""
    run_type: RunType
    """Run type of the rasters the step writes."""
    raster_addresser: SFMSNGRasterAddresser
    seed_run_type: RunType | None = None
    """Run type of what it reads, if not ``run_type``: a forecast's first day reads actuals."""

    def __post_init__(self):
        if self.seed_run_type is None:
            object.__setattr__(self, "seed_run_type", self.run_type)

    def seed_keys(self, params: Iterable[FWIParameter] | None = None) -> FWIKeys:
        """
        The keys of the rasters the step reads: the previous step's value of each index calculated
        from it, and each input from outside the graph at its cadence's step in effect. An hour
        reads today's daily BUI from 20:00 UTC, and yesterday's before.

        :param params: Only these seeds, e.g. ``graph.external_inputs``, or all of them when None
        :return: Key of each seed raster
        """
        # the hour before for hourly, the day before for daily
        previous_step = self.graph.cadence.previous(self.target_datetime)
        sources = {
            **{
                param: (self.graph.cadence, previous_step)
                for param in self.graph.previous_value_indices
            },
            **{
                param: (cadence, cadence.step_at(self.target_datetime))
                for param, cadence in self.graph.inputs_from.items()
            },
        }
        wanted = sources.keys() if params is None else set(params)
        return {
            param: self.raster_addresser.get_index_key(step, param, self.seed_run_type, cadence)
            for param, (cadence, step) in sources.items()
            if param in wanted
        }

    async def missing_seeds(
        self, s3_client: S3Client, params: Iterable[FWIParameter] | None = None
    ) -> list[str]:
        """
        The seeds that don't exist.

        :param s3_client: Client the seeds are looked up with
        :param params: Only these seeds, or all of them when None
        :return: ``param=key`` for each missing seed, empty when all exist
        """
        return [
            f"{param.value}={key}"
            for param, key in self.seed_keys(params).items()
            if not await s3_client.all_objects_exist(key)
        ]

    def output_keys(self) -> FWIKeys:
        """The keys of the rasters the step writes: one per index the graph calculates."""
        return {
            node.fwi_param: self.raster_addresser.get_index_key(
                self.target_datetime, node.fwi_param, self.run_type, self.graph.cadence
            )
            for node in self.graph.nodes
        }

    async def is_complete(self, s3_client: S3Client) -> bool:
        """Whether every raster the step writes exists."""
        return await s3_client.all_objects_exist(*self.output_keys().values())


@dataclass(frozen=True)
class FWIGraph:
    """The FWI equations one cadence calculates, and where their other inputs come from."""

    cadence: Cadence
    nodes: tuple[FWINode, ...]
    inputs_from: Mapping[FWIParameter, Cadence] = field(default_factory=dict)
    """The cadence each input fed from outside the graph comes from: hourly reads the daily BUI."""

    def __post_init__(self):
        outputs = [node.fwi_param for node in self.nodes]
        if len(set(outputs)) != len(outputs):
            raise ValueError(f"Each index needs exactly one equation: {outputs}")
        for node in self.nodes:
            if node.reads_previous_value and node.reset is None:
                raise ValueError(
                    f"{node.fwi_param.value} reads its previous value but has no station reset"
                )
        uncalculated = {
            param
            for node in self.nodes
            for param in node.equation.required_index_params
            if param not in outputs
        }
        if uncalculated != set(self.inputs_from):
            raise ValueError(
                "Every input no equation calculates needs a cadence to come from, and only those: "
                f"needs {sorted(param.value for param in uncalculated)}, "
                f"has {sorted(param.value for param in self.inputs_from)}"
            )
        # fails on equations that feed each other, which have no order to calculate them in
        TopologicalSorter(self._same_step_inputs).prepare()

    @cached_property
    def _same_step_inputs(self) -> dict[FWIParameter, list[FWIParameter]]:
        """
        Each index's inputs that the graph calculates in the same step. An equation reading its own
        index reads the previous step's value, a seed, so that input isn't one of them.
        """
        calculated = {node.fwi_param for node in self.nodes}
        return {
            node.fwi_param: [
                param
                for param in node.equation.required_index_params
                if param in calculated and param != node.fwi_param
            ]
            for node in self.nodes
        }

    @cached_property
    def order(self) -> tuple[FWINode, ...]:
        """The nodes, each after the nodes that calculate its inputs."""
        by_output = {node.fwi_param: node for node in self.nodes}
        return tuple(
            by_output[param] for param in TopologicalSorter(self._same_step_inputs).static_order()
        )

    @property
    def previous_value_indices(self) -> tuple[FWIParameter, ...]:
        """Indices whose equation reads their own value at the previous step."""
        return tuple(node.fwi_param for node in self.nodes if node.reads_previous_value)

    @property
    def external_inputs(self) -> tuple[FWIParameter, ...]:
        """Indices the equations read that no equation in the graph calculates."""
        return tuple(self.inputs_from)

    def raster_keys_for(
        self,
        target_datetime: datetime,
        run_type: RunType,
        raster_addresser: SFMSNGRasterAddresser,
        seed_run_type: RunType | None = None,
    ) -> StepRasterKeys:
        """
        The keys of the rasters this graph reads (seeds) and writes (outputs) for one step at
        ``target_datetime``. Building it doesn't calculate anything, so jobs use it to check what
        exists before starting a run, e.g. which hours are already complete, or whether the daily
        BUI is there yet.

        :param target_datetime: UTC datetime of the step
        :param run_type: Run type of the rasters the step writes
        :param raster_addresser: Addresser naming the step's keys
        :param seed_run_type: Run type of the rasters it reads, when not ``run_type``
        :return: The step's raster keys
        """
        return StepRasterKeys(self, target_datetime, run_type, raster_addresser, seed_run_type)

    def _run_raster_keys(self, context: SFMSRunContext) -> StepRasterKeys:
        """
        The keys of the rasters the run's step reads and writes. It reads actuals when the
        previous step falls on the run's ``seed_actual_date``, and forecasts otherwise: an actual
        run and the first forecast date start from actuals, later forecast dates from the forecast
        before them.
        """
        target_datetime = context.datetime_to_process
        seed_run_type = (
            RunType.ACTUAL
            if self.cadence.previous(target_datetime).date() == context.seed_actual_date
            else RunType.FORECAST
        )
        return self.raster_keys_for(
            target_datetime, context.run_type, context.raster_addresser, seed_run_type
        )

    async def execute(
        self,
        context: SFMSRunContext,
        weather_keys: WeatherKeys,
        reset_observations: Sequence[SFMSStationWeather] | None = None,
    ) -> FWIKeys | None:
        """
        Calculate the run's step of the graph: forward from its seeds, or, given
        ``reset_observations``, interpolating the ``previous_value_indices`` from those station
        observations and calculating the rest. Daily runs reset FFMC, DMC and DC on April and May
        Mondays; hourly runs reset FFMC when there's no previous hour to calculate forward from.

        :param context: The run calculating the step, which sets when it is, tracks each index as
            a job and records it in the run's manifest
        :param weather_keys: The step's weather rasters
        :param reset_observations: The step's station observations, to reset the
            ``previous_value_indices`` from
        :return: Keys of the graph's index rasters, or None when seeds are missing
        """
        rasters = self._run_raster_keys(context)
        # reset indices are interpolated, so only the inputs from outside the graph are seeds
        seed_params = (
            self.external_inputs
            if reset_observations is not None
            else self.previous_value_indices + self.external_inputs
        )
        seeds = await self._seeds_or_skip(context, rasters, seed_params)
        if seeds is None:
            return None
        interpolated: FWIKeys = {}
        if reset_observations is not None:
            interpolated = await self._interpolate_previous_value_indices(
                context, rasters, reset_observations
            )
        else:
            logger.info(
                "Calculating %s %s FWI from existing rasters for %s",
                context.run_type.value,
                self.cadence.name,
                context.datetime_to_process.isoformat(),
            )
        return await self._calculate_indices(context, weather_keys, seeds, interpolated)

    async def _interpolate_previous_value_indices(
        self,
        context: SFMSRunContext,
        rasters: StepRasterKeys,
        station_weather: Sequence[SFMSStationWeather],
    ) -> FWIKeys:
        """Interpolate each of ``previous_value_indices`` from station observations, as a job."""
        logger.info(
            "Interpolating %s %s from station observations for %s",
            self.cadence.name,
            ", ".join(param.value for param in self.previous_value_indices),
            context.datetime_to_process.isoformat(),
        )
        mask_path = context.raster_addresser.get_mask_key()
        context.manifest.record_static_rasters({"mask": mask_path})
        outputs = rasters.output_keys()
        interpolated: FWIKeys = {}
        for node in self.nodes:
            if node.reset is None or not node.reads_previous_value:
                continue
            interpolated[node.fwi_param] = await interpolate_raster(
                context,
                node.reset.job_name,
                node.fwi_param,
                outputs[node.fwi_param],
                Interpolator(mask_path, node.reset.build_field(station_weather)),
            )
        return interpolated

    async def _seeds_or_skip(
        self, context: SFMSRunContext, rasters: StepRasterKeys, params: Iterable[FWIParameter]
    ) -> FWIKeys | None:
        """
        The keys of the seeds for ``params``, recorded in the run's manifest, when they all exist.

        Missing seeds are recorded as a failure, and FWI is skipped: a run can legitimately start
        without seeds (season start, backfills) and still produces weather.
        """
        missing = await rasters.missing_seeds(context.s3_client, params)
        if missing:
            message = (
                f"Missing {rasters.seed_run_type.value} seed rasters for {self.cadence.name} FWI "
                f"at {context.datetime_to_process.isoformat()}: {', '.join(missing)}"
            )
            # recorded so a run without FWI or FBP isn't reported as a success
            context.manifest.record_failure("fwi_seed_check", RuntimeError(message))
            logger.warning("Skipping FWI calculations because %s", message)
            return None
        keys = rasters.seed_keys(params)
        context.manifest.record_seed_rasters(keys)
        return keys

    async def _calculate_indices(
        self,
        context: SFMSRunContext,
        weather_keys: WeatherKeys,
        seeds: FWIKeys,
        step_keys: FWIKeys,
    ) -> FWIKeys:
        """
        Calculate the equations the step doesn't have the output of yet, in dependency order.

        Each equation reads this step's value of an input once the step has it, and the seed
        until then: FFMC reads the previous step's FFMC, and ISI then reads the FFMC just
        calculated.
        """
        keys = dict(step_keys)
        for node in self.order:
            if node.fwi_param in keys:
                continue
            index_keys = {
                param: keys[param] if param in keys else seeds[param]
                for param in node.equation.required_index_params
            }
            keys[node.fwi_param] = await self._calculate_index(
                context, node, weather_keys, index_keys
            )
        return keys

    async def _calculate_index(
        self,
        context: SFMSRunContext,
        node: FWINode,
        weather_keys: WeatherKeys,
        index_keys: FWIKeys,
    ) -> S3Key:
        """Calculate one index as a tracked job, recording it in the run's manifest."""

        async def _calculate() -> FWIInputs:
            inputs = context.raster_addresser.get_fwi_inputs(
                context.datetime_to_process,
                node.fwi_param,
                context.run_type,
                weather_keys,
                index_keys,
                self.cadence,
            )
            await FWIProcessor(context.datetime_to_process).calculate_index(
                context.s3_client, multi_wps_dataset_context, node.equation, inputs
            )
            return inputs

        inputs = await context.track(node.job_name, _calculate)
        context.manifest.record_raster_output(node.fwi_param, inputs.output_key)
        return inputs.output_key


DAILY_FWI_GRAPH = FWIGraph(
    DAILY_CADENCE,
    (
        FWINode(
            FFMCCalculator(),
            SFMSRunLogJobName.FFMC_CALCULATION,
            StationReset(SFMSRunLogJobName.FFMC_INTERPOLATION, build_ffmc_field),
        ),
        FWINode(
            DMCCalculator(),
            SFMSRunLogJobName.DMC_CALCULATION,
            StationReset(SFMSRunLogJobName.DMC_INTERPOLATION, build_dmc_field),
        ),
        FWINode(
            DCCalculator(),
            SFMSRunLogJobName.DC_CALCULATION,
            StationReset(SFMSRunLogJobName.DC_INTERPOLATION, build_dc_field),
        ),
        FWINode(ISICalculator(), SFMSRunLogJobName.ISI_CALCULATION),
        FWINode(BUICalculator(), SFMSRunLogJobName.BUI_CALCULATION),
        FWINode(FWIFinalCalculator(), SFMSRunLogJobName.FWI_CALCULATION),
    ),
)

HOURLY_FWI_GRAPH = FWIGraph(
    HOURLY_CADENCE,
    (
        FWINode(
            HourlyFFMCCalculator(),
            SFMSRunLogJobName.HOURLY_FFMC_CALCULATION,
            StationReset(SFMSRunLogJobName.HOURLY_FFMC_INTERPOLATION, build_ffmc_field),
        ),
        FWINode(ISICalculator(), SFMSRunLogJobName.HOURLY_ISI_CALCULATION),
        FWINode(FWIFinalCalculator(), SFMSRunLogJobName.HOURLY_FWI_CALCULATION),
    ),
    # hourly FWI is the hour's ISI and the daily BUI
    inputs_from={FWIParameter.BUI: DAILY_CADENCE},
)
