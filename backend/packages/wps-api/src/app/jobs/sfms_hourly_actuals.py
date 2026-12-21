"""
Job for running SFMS hourly actuals weather interpolation and hourly FFMC, ISI and FWI.

Each run calculates every hour from the earliest one in the last 48 that's missing any of its
hourly indices, up to the current hour. The first of those hours calculates forward from the hour
before it when that hour is complete, and otherwise resets FFMC from station observations.

Usage:
    python -m app.jobs.sfms_hourly_actuals
"""

import argparse
import asyncio
import logging
import os
import sys
from datetime import UTC, datetime

from aiohttp import ClientSession
from wps_sfms.raster_graph import HOURLY_GRAPH, Target
from wps_sfms.rasters import FWIKeys
from wps_sfms.run_context import SFMSRunContext
from wps_sfms.sfmsng_raster_addresser import SFMSNGRasterAddresser
from wps_shared.chatops_notification import send_chatops_notification
from wps_shared.db.crud.fuel_layer import get_fuel_type_raster_by_year
from wps_shared.db.crud.sfms_run import save_sfms_run
from wps_shared.db.database import get_async_read_session_scope, get_async_write_session_scope
from wps_shared.db.models.auto_spatial_advisory import RunTypeEnum
from wps_shared.db.models.fuel_type_raster import FuelTypeRaster
from wps_shared.run_type import RunType
from wps_shared.sfms.cadence import DAILY_CADENCE, HOURLY_CADENCE
from wps_shared.sfms.raster_addresser import FWIParameter, SFMSInterpolatedWeatherParameter
from wps_shared.utils.s3_client import S3Client
from wps_shared.utils.time import assert_all_utc, get_utc_now
from wps_shared.wps_logging import configure_logging
from wps_wf1.wfwx_api import WfwxApi

logger = logging.getLogger(__name__)

LOOKBACK_HOURS = 48
"""How many hours, up to and including the current one, a run fills in."""


def lookback(current_hour: datetime) -> list[datetime]:
    """The hours a run fills in, oldest first, up to and including ``current_hour``."""
    return [current_hour - HOURLY_CADENCE.step * back for back in reversed(range(LOOKBACK_HOURS))]


def fwi_output_keys(hour: datetime, raster_addresser: SFMSNGRasterAddresser) -> FWIKeys:
    """The keys an actual run of ``hour`` writes its FWI indices to, as its walk plans them."""
    return {
        raster: key
        for planned in HOURLY_GRAPH.walk(Target(hour, RunType.ACTUAL), raster_addresser)
        for raster, key in planned.output_keys.items()
        if isinstance(raster, FWIParameter)
    }


def hours_to_calculate(
    hours: list[datetime], existing: set[str], raster_addresser: SFMSNGRasterAddresser
) -> list[datetime]:
    """
    Every hour from the earliest that's missing any hourly index. The hours after it are
    recalculated too, since each hour's FFMC is calculated forward from the one before.

    :param hours: The lookback's hours, oldest first
    :param existing: The keys that exist, from ``existing_keys``
    :param raster_addresser: Addresser naming the hourly index keys
    :return: The hours to calculate, oldest first, empty when every hour has its indices
    """
    for index, hour in enumerate(hours):
        if not all(key in existing for key in fwi_output_keys(hour, raster_addresser).values()):
            return hours[index:]
    return []


async def existing_keys(
    hours: list[datetime], raster_addresser: SFMSNGRasterAddresser, s3_client: S3Client
) -> set[str]:
    """
    The keys of every hourly actual raster on the hours' days, and every daily actual raster on
    the days they read their daily BUI from. One listing per day, rather than a request per
    raster: the lookback spans at most three days.
    """
    hourly_days = sorted({hour.date() for hour in hours})
    daily_days = sorted({DAILY_CADENCE.step_at(hour).date() for hour in hours})
    prefixes = [
        raster_addresser.get_raster_prefix(day, RunType.ACTUAL, HOURLY_CADENCE)
        for day in hourly_days
    ] + [
        raster_addresser.get_raster_prefix(day, RunType.ACTUAL, DAILY_CADENCE) for day in daily_days
    ]
    return {key for prefix in prefixes async for key in s3_client.iter_keys(prefix)}


async def run_sfms_hourly_actual(
    hour: datetime,
    *,
    existing: set[str],
    reset_from_stations: bool,
    wfwx_api: WfwxApi,
    s3_client: S3Client,
    raster_addresser: SFMSNGRasterAddresser,
    fuel_type_raster: FuelTypeRaster,
) -> FWIKeys:
    """
    Interpolate one hour's weather and calculate its hourly FFMC, ISI and FWI, doing only what
    the hour is missing: its weather is reused when it's already there, and its FWI is skipped
    while there's no daily BUI to calculate it from, all winter or until that evening's daily
    run writes it.

    :param hour: The hour to calculate, on the hour in UTC
    :param existing: The keys that exist, from ``existing_keys``
    :param reset_from_stations: Interpolate FFMC from station observations, rather than
        calculating it forward from the previous hour's
    :param wfwx_api: Client the hour's station observations are fetched with
    :param s3_client: Client the hour's rasters are read and written with
    :param raster_addresser: Addresser naming the hour's raster keys
    :param fuel_type_raster: Base fuel grid the rasters are gridded to
    :return: Keys of the index rasters the hour produced: none when it started no run, and no FWI
        without the daily BUI. Without its FFMC, the previous hour's, it produces none.
    """
    weather_keys = {
        param: raster_addresser.get_weather_key(hour, param, RunType.ACTUAL, HOURLY_CADENCE)
        for param in SFMSInterpolatedWeatherParameter
    }
    weather_complete = all(key in existing for key in weather_keys.values())
    target = Target(hour, RunType.ACTUAL, reset_from_stations=reset_from_stations)
    daily_bui_keys = [
        key
        for planned in HOURLY_GRAPH.walk(target, raster_addresser)
        for key in planned.latest_daily_keys.values()
    ]
    has_daily_bui = all(key in existing for key in daily_bui_keys)
    if weather_complete and not has_daily_bui:
        # nothing to do until the daily BUI exists, so no run is started for the hour
        logger.info("No daily BUI for %s yet: skipping its FWI", hour.isoformat())
        return {}

    station_hourlies = await wfwx_api.get_sfms_hourly_weather_all_stations(hour)
    logger.info("Retrieved %s hourly actuals for %s", len(station_hourlies), hour.isoformat())
    if not station_hourlies:
        raise RuntimeError(f"No hourly station observations found for {hour.isoformat()}")

    station_codes = [hourly.code for hourly in station_hourlies]
    run_datetime = get_utc_now()
    # committed before any job runs, so every run log row and manifest can be joined to it
    async with get_async_write_session_scope() as db_session:
        sfms_run_id = await save_sfms_run(
            db_session,
            RunTypeEnum.actual,
            hour.date(),
            run_datetime,
            station_codes,
            cadence=HOURLY_CADENCE,
        )

    ctx = SFMSRunContext.start(
        target=target,
        sfms_run_id=sfms_run_id,
        run_datetime=run_datetime,
        s3_client=s3_client,
        raster_addresser=raster_addresser,
        fuel_type_raster=fuel_type_raster,
        station_codes=station_codes,
    )
    plan = await HOURLY_GRAPH.plan(
        target,
        raster_addresser,
        s3_client,
        # an hour's weather from an earlier run is reused rather than interpolated again
        provided=weather_keys if weather_complete else None,
    )
    result = await HOURLY_GRAPH.execute(ctx, plan, station_hourlies)
    return result.keys_of(FWIParameter)


async def run_sfms_hourly_actuals(current_hour: datetime) -> None:
    """
    Calculate every hour in the lookback from the earliest missing any hourly index, up to the
    current. An hour skipped for want of a daily BUI is picked up by a later run once it exists.
    """
    assert_all_utc(current_hour)
    raster_addresser = SFMSNGRasterAddresser()

    async with get_async_read_session_scope() as db_session:
        fuel_type_raster = await get_fuel_type_raster_by_year(db_session, current_hour.year)
    if fuel_type_raster is None:
        raise RuntimeError(f"No fuel type raster found for {current_hour.year}")
    logger.info("Using reference raster: %s", fuel_type_raster.object_store_path)

    async with S3Client() as s3_client:
        lookback_hours = lookback(current_hour)
        existing = await existing_keys(lookback_hours, raster_addresser, s3_client)
        hours = hours_to_calculate(lookback_hours, existing, raster_addresser)
        if not hours:
            logger.info("Every hour up to %s is calculated", current_hour.isoformat())
            return
        logger.info("Calculating hours %s to %s", hours[0].isoformat(), hours[-1].isoformat())

        # each hour's FFMC is calculated forward from the previous hour's FFMC, and reset from
        # station observations when there isn't one. FFMC doesn't read the daily BUI, so an hour
        # can have its FFMC without its FWI, all winter
        previous_hour = HOURLY_CADENCE.previous(hours[0])
        has_previous_ffmc = await s3_client.all_objects_exist(
            fwi_output_keys(previous_hour, raster_addresser)[FWIParameter.FFMC]
        )
        async with ClientSession() as client_session:
            wfwx_api = WfwxApi(client_session)
            for hour in hours:
                fwi_keys = await run_sfms_hourly_actual(
                    hour,
                    existing=existing,
                    reset_from_stations=not has_previous_ffmc,
                    wfwx_api=wfwx_api,
                    s3_client=s3_client,
                    raster_addresser=raster_addresser,
                    fuel_type_raster=fuel_type_raster,
                )
                # written by this run, or by an earlier one when this run started none
                has_previous_ffmc = (
                    FWIParameter.FFMC in fwi_keys
                    or fwi_output_keys(hour, raster_addresser)[FWIParameter.FFMC] in existing
                )


def parse_hour(value: str) -> datetime:
    """Parse a YYYY-MM-DDTHH CLI hour, in UTC."""
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H").replace(tzinfo=UTC)
    except ValueError as error:
        raise argparse.ArgumentTypeError("hour must use YYYY-MM-DDTHH, in UTC") from error


def build_arg_parser() -> argparse.ArgumentParser:
    """Build CLI parser for the SFMS hourly actuals job."""
    parser = argparse.ArgumentParser(
        description="Calculate hourly FFMC, ISI and FWI for any missing hour in the last 48."
    )
    parser.add_argument(
        "hour",
        nargs="?",
        type=parse_hour,
        help="Hour to run as, in UTC; defaults to the current hour",
    )
    return parser


def main():
    """Kick off the hourly FFMC, ISI and FWI calculations."""
    parser = build_arg_parser()
    args = parser.parse_args()
    current_hour = args.hour or HOURLY_CADENCE.step_at(get_utc_now())

    try:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        loop.run_until_complete(run_sfms_hourly_actuals(current_hour))

        # Exit with 0 - success.
        sys.exit(os.EX_OK)
    except Exception as exception:
        # Exit non 0 - failure.
        logger.error("Failed to run SFMS hourly actuals.", exc_info=exception)
        rc_message = ":scream: Encountered error running SFMS hourly actuals"
        send_chatops_notification(rc_message, exception)
        sys.exit(os.EX_SOFTWARE)


if __name__ == "__main__":
    configure_logging()
    main()
