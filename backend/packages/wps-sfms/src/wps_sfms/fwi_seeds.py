"""
The seeds an FWI graph starts a step from: the previous step's value of each index it carries
forward, and the daily run's value of each input fed from outside it.
"""

import logging
from collections.abc import Iterable
from datetime import datetime

from wps_shared.run_type import RunType
from wps_shared.sfms.raster_addresser import FWIParameter
from wps_shared.utils.s3_client import S3Client

from wps_sfms.cadence import DAILY
from wps_sfms.fwi_graph import FWIGraph
from wps_sfms.run_context import FWIKeys, SFMSRunContext
from wps_sfms.sfmsng_raster_addresser import SFMSNGRasterAddresser

logger = logging.getLogger(__name__)

DAILY_INDEX_HOUR_UTC = 20
"""The hour daily indices are calculated for: an hour from then on reads that day's daily
indices, and an earlier hour reads the day before's."""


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
