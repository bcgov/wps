"""
One hour of SFMS rasters: the hour's weather, then its FFMC, ISI and FWI, each step handed the
rasters it reads as the outputs of the steps before it.
"""

import logging
from collections.abc import Sequence
from dataclasses import dataclass

from wps_shared.schemas.sfms import SFMSStationWeather
from wps_shared.sfms.raster_addresser import S3Key

from wps_sfms.run_context import SFMSRunContext
from wps_sfms.steps.fwi import (
    calculate_hourly_ffmc,
    calculate_hourly_fwi,
    calculate_hourly_isi,
    interpolate_hourly_ffmc_from_stations,
)
from wps_sfms.steps.weather import HOURLY_WEATHER_JOBS, WeatherKeys, interpolate_weather

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class HourlyRasterKeys:
    """The S3 keys of the rasters one hour's run wrote or reused."""

    weather: WeatherKeys
    ffmc: S3Key
    isi: S3Key
    fwi: S3Key | None
    """None while there's no daily BUI to calculate it from."""


async def run_hour(
    run_context: SFMSRunContext,
    station_weather: Sequence[SFMSStationWeather],
    *,
    interpolated_weather: WeatherKeys | None,
    previous_ffmc: S3Key | None,
    daily_bui: S3Key | None,
) -> HourlyRasterKeys:
    """
    Calculate one hour's rasters and write the run's manifest, with the error if a step fails.

    :param run_context: The hour's run
    :param station_weather: The hour's station observations
    :param interpolated_weather: The hour's weather, when an earlier run already interpolated it
    :param previous_ffmc: The hour before's FFMC to calculate forward from, or None to
        interpolate FFMC from the stations instead
    :param daily_bui: The latest daily BUI, which hourly FWI reads. There's none all winter, or
        until that evening's daily run writes it, and then FWI isn't calculated.
    :return: The keys of the hour's rasters
    """
    try:
        weather_keys = interpolated_weather or await interpolate_weather(
            run_context, station_weather, HOURLY_WEATHER_JOBS
        )
        if previous_ffmc is None:
            ffmc = await interpolate_hourly_ffmc_from_stations(run_context, station_weather)
        else:
            ffmc = await calculate_hourly_ffmc(run_context, weather_keys, previous_ffmc)
        isi = await calculate_hourly_isi(run_context, ffmc, weather_keys.wind_speed)
        if daily_bui is None:
            logger.info(
                "No daily BUI for %s yet: skipping its FWI", run_context.target_datetime.isoformat()
            )
            fwi = None
        else:
            fwi = await calculate_hourly_fwi(run_context, isi, daily_bui)
    except Exception as error:
        await run_context.write_manifest(error)
        raise
    await run_context.write_manifest()
    return HourlyRasterKeys(weather=weather_keys, ffmc=ffmc, isi=isi, fwi=fwi)
