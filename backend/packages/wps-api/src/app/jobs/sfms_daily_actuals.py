"""
Job for running SFMS daily actuals weather interpolation and FWI processing.

Usage:
    python -m app.jobs.sfms_daily_actuals "YYYY-MM-DD"
    python -m app.jobs.sfms_daily_actuals  # Uses current date
"""

import asyncio
import logging
import os
import sys
from datetime import UTC, datetime, timedelta

from aiohttp import ClientSession
from wps_sfms.danger_rating_step import interpolate_danger_rating
from wps_sfms.fbp_step import calculate_primary_fbp
from wps_sfms.fmc_step import calculate_fmc
from wps_sfms.fwi_graph import DAILY_FWI_GRAPH
from wps_sfms.ignition_probability_step import calculate_ignition_probability
from wps_sfms.run_context import SFMSRunContext
from wps_sfms.sfmsng_raster_addresser import SFMSNGRasterAddresser
from wps_sfms.temporal_fuel_step import resolve_temporal_fuel
from wps_sfms.weather_step import interpolate_weather
from wps_shared.chatops_notification import send_chatops_notification
from wps_shared.db.crud.fuel_layer import get_fuel_type_raster_by_year
from wps_shared.db.crud.sfms_run import save_sfms_run
from wps_shared.db.database import get_async_read_session_scope, get_async_write_session_scope
from wps_shared.db.models.auto_spatial_advisory import RunTypeEnum
from wps_shared.run_type import RunType
from wps_shared.sfms.cadence import DAILY_CADENCE
from wps_shared.utils.s3 import gdal_s3_run_cache
from wps_shared.utils.s3_client import S3Client
from wps_shared.utils.time import assert_all_utc, get_utc_now
from wps_shared.wps_logging import configure_logging
from wps_wf1.wfwx_api import WfwxApi

logger = logging.getLogger(__name__)


def is_fwi_interpolation_day(dt: datetime) -> bool:
    """Return True if FWI indices should be re-interpolated from station observations.

    Re-interpolation resets the FWI grid from measured station values rather than
    calculating forward from yesterday's raster. This happens every Monday in
    April and May to align with the start of the fire season.
    """
    return dt.weekday() == 0 and dt.month in (4, 5)


async def run_sfms_daily_actuals(target_date: datetime, reset_fwi: bool = False) -> bool:
    """
    Run SFMS daily weather interpolation and FWI updates for the given date.

    :param target_date: The date to run, as a UTC datetime
    :param reset_fwi: Reset FFMC, DMC and DC from station observations, whatever the date,
        rather than calculating them forward from the day before
    :return: Whether FWI was calculated: False when its previous-day seeds were missing
    """
    # One remote-file cache for the whole run, so inputs read by several steps are fetched once
    with gdal_s3_run_cache():
        return await _run_sfms_daily_actuals(target_date, reset_fwi)


async def _run_sfms_daily_actuals(target_date: datetime, reset_fwi: bool) -> bool:
    assert_all_utc(target_date)
    logger.info("Starting SFMS daily actuals for %s", target_date.date())

    raster_addresser = SFMSNGRasterAddresser()

    datetime_to_process = DAILY_CADENCE.step_for(target_date.date())

    async with get_async_read_session_scope() as db_session:
        fuel_type_raster = await get_fuel_type_raster_by_year(db_session, datetime_to_process.year)
    if fuel_type_raster is None:
        raise RuntimeError(f"No fuel type raster found for {datetime_to_process.year}")
    logger.info("Using reference raster: %s", fuel_type_raster.object_store_path)

    async with S3Client() as s3_client:
        # Fetch station observations from WF1
        async with ClientSession() as session:
            wfwx_api = WfwxApi(session)
            sfms_actuals = await wfwx_api.get_sfms_daily_weather_all_stations(datetime_to_process)

        if not sfms_actuals:
            raise RuntimeError(f"No station observations found for {datetime_to_process}")

        station_codes = [actual.code for actual in sfms_actuals]
        saved_run_datetime = get_utc_now()
        # committed before any job runs, so every run log row and manifest can be joined to it
        async with get_async_write_session_scope() as session:
            sfms_run_id = await save_sfms_run(
                session,
                RunTypeEnum.actual,
                datetime_to_process.date(),
                saved_run_datetime,
                station_codes,
                cadence=DAILY_CADENCE,
            )

        ctx = SFMSRunContext.start(
            datetime_to_process=datetime_to_process,
            run_type=RunType.ACTUAL,
            sfms_run_id=sfms_run_id,
            run_datetime=saved_run_datetime,
            s3_client=s3_client,
            raster_addresser=raster_addresser,
            fuel_type_raster=fuel_type_raster,
            seed_actual_date=(datetime_to_process - timedelta(days=1)).date(),
            station_codes=station_codes,
        )
        try:
            fmc_key = await calculate_fmc(ctx)
            weather_keys = await interpolate_weather(ctx, sfms_actuals)
            await interpolate_danger_rating(ctx, sfms_actuals)
            reset = reset_fwi or is_fwi_interpolation_day(datetime_to_process)
            fwi_keys = await DAILY_FWI_GRAPH.execute(
                ctx, weather_keys, reset_observations=sfms_actuals if reset else None
            )
            # None when the run had no previous-day seeds to calculate FWI from
            if fwi_keys is not None:
                temporal_fuel_path = await resolve_temporal_fuel(ctx)
                await calculate_primary_fbp(
                    ctx, temporal_fuel_path, fmc_key, weather_keys, fwi_keys
                )
                await calculate_ignition_probability(ctx, temporal_fuel_path, fwi_keys)
            await ctx.write_manifest()
        except Exception as error:
            await ctx.write_manifest(error, step="daily_actuals")
            raise

    if fwi_keys is None:
        logger.info(
            "SFMS daily actuals completed for %s. "
            "FWI and FBP skipped because seeds are unavailable",
            target_date.date(),
        )
    else:
        logger.info("SFMS daily actuals completed successfully for %s", target_date.date())
    return fwi_keys is not None


def main():
    """Main entry point for the job."""
    if len(sys.argv) > 1:
        try:
            target_date = datetime.strptime(sys.argv[1], "%Y-%m-%d").replace(tzinfo=UTC)
        except ValueError:
            logger.error("Error: Please provide the date in 'YYYY-MM-DD' format")
            sys.exit(1)
    else:
        target_date = get_utc_now()

    try:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        loop.run_until_complete(run_sfms_daily_actuals(target_date))
    except Exception as exception:
        logger.exception("An exception occurred while running SFMS daily actuals")
        chatops_message = "Encountered error running SFMS daily actuals"
        send_chatops_notification(chatops_message, exception)
        sys.exit(os.EX_SOFTWARE)


if __name__ == "__main__":
    configure_logging()
    main()
