"""
A raster graph's target, and how the S3 keys its step reads and writes are named at a graph's
cadence. The names depend on the cadence as well as the datetime: 20:00 UTC is both a daily and
an hourly step, written to different folders. The functions are stateless; the graph calls them
with its own cadence when it walks a target.
"""

from dataclasses import dataclass
from datetime import date, datetime

from wps_shared.run_type import RunType
from wps_shared.sfms.cadence import DAILY_CADENCE, Cadence
from wps_shared.sfms.raster_addresser import (
    FBPParameter,
    FWIParameter,
    S3Key,
    SFMSInterpolatedWeatherParameter,
)

from wps_sfms.rasters import DerivedRaster, Raster
from wps_sfms.sfmsng_raster_addresser import SFMSNGRasterAddresser


@dataclass(frozen=True)
class Target:
    """
    What a graph is asked to produce: the step at ``target_datetime``, of one run type, how
    it's seeded and whether it's reset. It names no graph: a graph is given one to walk it or
    execute a run of it.
    """

    target_datetime: datetime
    """UTC datetime of the step."""
    run_type: RunType
    """Run type of the rasters it writes."""
    seed_actual_date: date | None = None
    """For a forecast, the latest actual date it's calculated forward from."""
    reset_from_stations: bool = False
    """Whether the nodes reading their previous value are calculated from the step's station
    observations instead."""


def seed_run_type(cadence: Cadence, target: Target) -> RunType:
    """
    Run type of a target's seeds. Actuals seed from actuals. A forecast seeds from actuals when its
    previous step falls on its ``seed_actual_date``, so a forecast batch's first date starts from
    actuals and later dates from the forecast before them.
    """
    previous_date = cadence.previous(target.target_datetime).date()
    if target.run_type == RunType.ACTUAL or previous_date == target.seed_actual_date:
        return RunType.ACTUAL
    return RunType.FORECAST


def previous_step_key(
    cadence: Cadence, target: Target, raster_addresser: SFMSNGRasterAddresser, raster: Raster
) -> S3Key:
    """
    The key of ``raster`` at the cadence's previous step: yesterday's for the daily graph, the last
    hour's for the hourly graph.
    """
    previous = cadence.previous(target.target_datetime)
    return raster_addresser.get_raster_key(
        previous, seed_run_type(cadence, target), raster.value, cadence
    )


def latest_daily_key(
    cadence: Cadence, target: Target, raster_addresser: SFMSNGRasterAddresser, raster: Raster
) -> S3Key:
    """
    The key of the latest daily ``raster`` at the step, whatever the cadence: today's from 20:00
    UTC, yesterday's before. The cadence decides only its run type, through ``seed_run_type``.
    """
    latest_daily = DAILY_CADENCE.step_at(target.target_datetime)
    return raster_addresser.get_raster_key(
        latest_daily, seed_run_type(cadence, target), raster.value, DAILY_CADENCE
    )


def output_key(
    cadence: Cadence, target: Target, raster_addresser: SFMSNGRasterAddresser, raster: Raster
) -> S3Key | None:
    """
    The key the step writes ``raster`` to, from the addresser function its node writes with, so
    the plan and the run name it the same way. None for temporal fuel, whose key is decided when
    it runs: a version of the date's fuel grid is reused, or the next version built.
    """
    target_datetime, run_type = target.target_datetime, target.run_type
    match raster:
        case SFMSInterpolatedWeatherParameter():
            return raster_addresser.get_weather_key(target_datetime, raster, run_type, cadence)
        case FWIParameter():
            return raster_addresser.get_index_key(target_datetime, raster, run_type, cadence)
        case FBPParameter():
            return raster_addresser.get_fbp_key(target_datetime, raster, run_type)
        case DerivedRaster.DANGER_RATING:
            return raster_addresser.get_danger_rating_key(target_datetime, run_type)
        case DerivedRaster.FMC:
            # FMC depends on the date alone, so it's shared by every run on the date
            return raster_addresser.get_fmc_key(target_datetime.date())
        case DerivedRaster.TEMPORAL_FUEL:
            return None
