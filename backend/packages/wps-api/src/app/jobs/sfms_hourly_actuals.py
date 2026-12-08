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
from wps_sfms.cadence import HOURLY_CADENCE
from wps_sfms.fwi_graph import HOURLY_FWI_GRAPH
from wps_sfms.run_context import FWIKeys, SFMSRunContext
from wps_sfms.sfmsng_raster_addresser import SFMSNGRasterAddresser
from wps_sfms.weather_step import interpolate_weather
from wps_shared.chatops_notification import send_chatops_notification
from wps_shared.db.crud.fuel_layer import get_fuel_type_raster_by_year
from wps_shared.db.crud.sfms_run import save_sfms_run
from wps_shared.db.database import get_async_read_session_scope, get_async_write_session_scope
from wps_shared.db.models.auto_spatial_advisory import RunTypeEnum
from wps_shared.db.models.fuel_type_raster import FuelTypeRaster
from wps_shared.run_type import RunType
from wps_shared.utils.s3_client import S3Client
from wps_shared.utils.time import assert_all_utc, get_utc_now
from wps_shared.wps_logging import configure_logging
from wps_wf1.wfwx_api import WfwxApi

logger = logging.getLogger(__name__)

LOOKBACK_HOURS = 48
"""How many hours, up to and including the current one, a run fills in."""


async def hours_to_calculate(
    current_hour: datetime, raster_addresser: SFMSNGRasterAddresser, s3_client: S3Client
) -> list[datetime]:
    """
    Every hour from the earliest in the lookback that's missing any hourly index, up to the
    current hour. An incomplete hour is recalculated in full.

    :param current_hour: The latest hour to calculate, on the hour in UTC
    :param raster_addresser: Addresser naming the hourly index keys
    :param s3_client: Client the hourly indices are looked up with
    :return: The hours to calculate, oldest first, empty when every hour is complete
    """
    hours = [current_hour - HOURLY_CADENCE.step * back for back in reversed(range(LOOKBACK_HOURS))]
    existing = await existing_keys(hours, raster_addresser, s3_client)  # one listing per day
    for index, hour in enumerate(hours):
        output_keys = HOURLY_FWI_GRAPH.raster_keys_for(
            hour, RunType.ACTUAL, raster_addresser
        ).output_keys()
        if not all(key in existing for key in output_keys.values()):
            return hours[index:]
    return []


async def existing_keys(
    hours: list[datetime], raster_addresser: SFMSNGRasterAddresser, s3_client: S3Client
) -> set[str]:
    """
    The keys of every hourly actual raster that exists on the hours' days. One listing per day,
    rather than a request per raster: the lookback spans at most three days.
    """
    days = sorted({hour.date() for hour in hours})
    prefixes = [
        raster_addresser.get_raster_prefix(day, RunType.ACTUAL, HOURLY_CADENCE) for day in days
    ]
    return {key for prefix in prefixes async for key in s3_client.iter_keys(prefix)}


async def run_sfms_hourly_actual(
    hour: datetime,
    *,
    reset_from_stations: bool,
    wfwx_api: WfwxApi,
    s3_client: S3Client,
    raster_addresser: SFMSNGRasterAddresser,
    fuel_type_raster: FuelTypeRaster,
) -> FWIKeys | None:
    """
    Interpolate one hour's weather and calculate its hourly FFMC, ISI and FWI.

    :param hour: The hour to calculate, on the hour in UTC
    :param reset_from_stations: Interpolate FFMC from station observations, rather than
        calculating it forward from the previous hour's
    :param wfwx_api: Client the hour's station observations are fetched with
    :param s3_client: Client the hour's rasters are read and written with
    :param raster_addresser: Addresser naming the hour's raster keys
    :param fuel_type_raster: Base fuel grid the rasters are gridded to
    :return: Keys of the hour's index rasters, or None when its seeds are missing
    :raises RuntimeError: When a daily seed of the hourly graph, the daily BUI, is missing,
        before anything is fetched or written for the hour
    """
    # a missing daily BUI means the daily run is broken: fail loudly rather than work around it
    rasters = HOURLY_FWI_GRAPH.raster_keys_for(hour, RunType.ACTUAL, raster_addresser)
    missing = await rasters.missing_seeds(s3_client, HOURLY_FWI_GRAPH.daily_seeds)
    if missing:
        raise RuntimeError(
            f"Missing daily seeds for hourly FWI at {hour.isoformat()}: {', '.join(missing)}"
        )

    station_hourlies = await wfwx_api.get_sfms_hourly_weather_all_stations(hour)
    logger.info("Retrieved %s hourly actuals for %s", len(station_hourlies), hour.isoformat())
    if not station_hourlies:
        raise RuntimeError(f"No hourly station observations found for {hour.isoformat()}")

    station_codes = [hourly.code for hourly in station_hourlies]
    run_datetime = get_utc_now()
    # committed before any job runs, so every run log row and manifest can be joined to it
    async with get_async_write_session_scope() as db_session:
        sfms_run_id = await save_sfms_run(
            db_session, RunTypeEnum.actual, hour.date(), run_datetime, station_codes
        )

    ctx = SFMSRunContext.start(
        datetime_to_process=hour,
        run_type=RunType.ACTUAL,
        sfms_run_id=sfms_run_id,
        run_datetime=run_datetime,
        s3_client=s3_client,
        raster_addresser=raster_addresser,
        fuel_type_raster=fuel_type_raster,
        seed_actual_date=HOURLY_CADENCE.previous(hour).date(),
        station_codes=station_codes,
        cadence=HOURLY_CADENCE,
    )
    try:
        weather_keys = await interpolate_weather(ctx, station_hourlies, HOURLY_CADENCE)
        fwi_keys = await HOURLY_FWI_GRAPH.execute(
            ctx, weather_keys, reset_observations=station_hourlies if reset_from_stations else None
        )
        await ctx.write_manifest()
        return fwi_keys
    except Exception as error:
        await ctx.write_manifest(error, step="hourly_actuals")
        raise


async def run_sfms_hourly_actuals(current_hour: datetime) -> None:
    """Calculate every hour in the lookback that's missing any hourly index, up to the current."""
    assert_all_utc(current_hour)
    raster_addresser = SFMSNGRasterAddresser()

    async with get_async_read_session_scope() as db_session:
        fuel_type_raster = await get_fuel_type_raster_by_year(db_session, current_hour.year)
    if fuel_type_raster is None:
        raise RuntimeError(f"No fuel type raster found for {current_hour.year}")
    logger.info("Using reference raster: %s", fuel_type_raster.object_store_path)

    async with S3Client() as s3_client:
        hours = await hours_to_calculate(current_hour, raster_addresser, s3_client)
        if not hours:
            logger.info("Every hour up to %s is calculated", current_hour.isoformat())
            return
        logger.info("Calculating hours %s to %s", hours[0].isoformat(), hours[-1].isoformat())

        # with no complete hour before the first, there's no FFMC to calculate forward from
        previous_hour = HOURLY_FWI_GRAPH.raster_keys_for(
            HOURLY_CADENCE.previous(hours[0]), RunType.ACTUAL, raster_addresser
        )
        reset_from_stations = not await previous_hour.is_complete(s3_client)
        async with ClientSession() as client_session:
            wfwx_api = WfwxApi(client_session)
            for hour in hours:
                fwi_keys = await run_sfms_hourly_actual(
                    hour,
                    reset_from_stations=reset_from_stations,
                    wfwx_api=wfwx_api,
                    s3_client=s3_client,
                    raster_addresser=raster_addresser,
                    fuel_type_raster=fuel_type_raster,
                )
                if fwi_keys is None:
                    # its manifest records which seed was missing; a later run retries the hour
                    raise RuntimeError(
                        f"Hourly FWI for {hour.isoformat()} was skipped: its seeds are missing"
                    )
                reset_from_stations = False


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
