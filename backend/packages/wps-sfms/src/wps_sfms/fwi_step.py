"""
The FWI steps of an SFMS run: calculating a step's FWI graph, from its seeds or from station
observations.

Daily runs calculate forward from yesterday's codes, or on April and May Mondays re-interpolate
them from station weather. Hourly runs calculate forward from the last hour's FFMC, or
re-interpolate it from station observations when there's no previous hour to calculate from.
"""

import logging
from datetime import datetime

from wps_shared.geospatial.wps_dataset import multi_wps_dataset_context
from wps_shared.run_type import RunType
from wps_shared.schemas.sfms import SFMSDaily, SFMSHourly
from wps_shared.sfms.raster_addresser import FWIParameter, S3Key
from wps_shared.utils.s3_client import S3Client

from wps_sfms.fwi_graph import FWIGraph
from wps_sfms.fwi_seeds import checked_seeds
from wps_sfms.interpolation.field import build_dc_field, build_dmc_field, build_ffmc_field
from wps_sfms.processors.fwi import FWIProcessor
from wps_sfms.processors.fwi_calculators import FWICalculator
from wps_sfms.processors.idw import Interpolator
from wps_sfms.raster_inputs import FWIInputs
from wps_sfms.run_context import FWIKeys, SFMSRunContext, WeatherKeys
from wps_sfms.sfmsng_raster_addresser import SFMSNGRasterAddresser
from wps_sfms.weather_step import interpolate_raster

logger = logging.getLogger(__name__)

STATION_FIELDS = {
    FWIParameter.FFMC: build_ffmc_field,
    FWIParameter.DMC: build_dmc_field,
    FWIParameter.DC: build_dc_field,
}
"""How each carried-forward index is built from station observations to interpolate it."""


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
