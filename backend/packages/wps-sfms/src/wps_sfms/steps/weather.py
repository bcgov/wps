"""Weather interpolated from station observations: temperature, RH, wind and precipitation."""

import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime

from wps_shared.db.models.sfms_run import SFMSRunLogJobName
from wps_shared.run_type import RunType
from wps_shared.schemas.sfms import SFMSStationWeather
from wps_shared.sfms.cadence import Cadence
from wps_shared.sfms.raster_addresser import (
    FWIParameter,
    S3Key,
    SFMSInterpolatedWeatherParameter,
)

from wps_sfms.interpolation.field import (
    build_dewpoint_field,
    build_precipitation_field,
    build_temperature_field,
    build_wind_speed_field,
    build_wind_vector_field,
)
from wps_sfms.processors.idw import Interpolator, RasterProcessor
from wps_sfms.processors.relative_humidity import RHInterpolator
from wps_sfms.processors.temperature import TemperatureInterpolator
from wps_sfms.processors.wind import WindDirectionInterpolator, WindSpeedInterpolator
from wps_sfms.run_context import SFMSRunContext
from wps_sfms.sfmsng_raster_addresser import SFMSNGRasterAddresser

logger = logging.getLogger(__name__)

WeatherJobs = Mapping[SFMSInterpolatedWeatherParameter, SFMSRunLogJobName]
"""The job each weather parameter's interpolation is tracked as."""

DAILY_WEATHER_JOBS: WeatherJobs = {
    SFMSInterpolatedWeatherParameter.TEMP: SFMSRunLogJobName.TEMPERATURE_INTERPOLATION,
    SFMSInterpolatedWeatherParameter.RH: SFMSRunLogJobName.RH_INTERPOLATION,
    SFMSInterpolatedWeatherParameter.WIND_SPEED: SFMSRunLogJobName.WIND_SPEED_INTERPOLATION,
    SFMSInterpolatedWeatherParameter.WIND_DIRECTION: SFMSRunLogJobName.WIND_DIRECTION_INTERPOLATION,
    SFMSInterpolatedWeatherParameter.PRECIP: SFMSRunLogJobName.PRECIPITATION_INTERPOLATION,
}
HOURLY_WEATHER_JOBS: WeatherJobs = {
    SFMSInterpolatedWeatherParameter.TEMP: SFMSRunLogJobName.HOURLY_TEMPERATURE_INTERPOLATION,
    SFMSInterpolatedWeatherParameter.RH: SFMSRunLogJobName.HOURLY_RH_INTERPOLATION,
    SFMSInterpolatedWeatherParameter.WIND_SPEED: SFMSRunLogJobName.HOURLY_WIND_SPEED_INTERPOLATION,
    SFMSInterpolatedWeatherParameter.WIND_DIRECTION: (
        SFMSRunLogJobName.HOURLY_WIND_DIRECTION_INTERPOLATION
    ),
    SFMSInterpolatedWeatherParameter.PRECIP: SFMSRunLogJobName.HOURLY_PRECIPITATION_INTERPOLATION,
}


@dataclass(frozen=True)
class WeatherKeys:
    """The S3 keys of one step's weather rasters."""

    temperature: S3Key
    relative_humidity: S3Key
    wind_speed: S3Key
    wind_direction: S3Key
    precipitation: S3Key

    def by_parameter(self) -> dict[SFMSInterpolatedWeatherParameter, S3Key]:
        return {
            SFMSInterpolatedWeatherParameter.TEMP: self.temperature,
            SFMSInterpolatedWeatherParameter.RH: self.relative_humidity,
            SFMSInterpolatedWeatherParameter.WIND_SPEED: self.wind_speed,
            SFMSInterpolatedWeatherParameter.WIND_DIRECTION: self.wind_direction,
            SFMSInterpolatedWeatherParameter.PRECIP: self.precipitation,
        }


def weather_keys(
    raster_addresser: SFMSNGRasterAddresser,
    target_datetime: datetime,
    run_type: RunType,
    cadence: Cadence,
) -> WeatherKeys:
    """The keys a step's weather is written to, so a job can check for weather already there."""

    def key(parameter: SFMSInterpolatedWeatherParameter) -> S3Key:
        return raster_addresser.get_weather_key(target_datetime, parameter, run_type, cadence)

    return WeatherKeys(
        temperature=key(SFMSInterpolatedWeatherParameter.TEMP),
        relative_humidity=key(SFMSInterpolatedWeatherParameter.RH),
        wind_speed=key(SFMSInterpolatedWeatherParameter.WIND_SPEED),
        wind_direction=key(SFMSInterpolatedWeatherParameter.WIND_DIRECTION),
        precipitation=key(SFMSInterpolatedWeatherParameter.PRECIP),
    )


async def interpolate_weather(
    run_context: SFMSRunContext,
    station_weather: Sequence[SFMSStationWeather],
    interpolation_jobs: WeatherJobs,
) -> WeatherKeys:
    """
    Interpolate the step's weather from its station observations, each parameter tracked as its
    own job and recorded in the manifest once it's written.

    :param run_context: The run
    :param station_weather: The step's station observations
    :param interpolation_jobs: The job each parameter's interpolation is tracked as
    :return: Keys of the weather rasters
    """
    raster_addresser = run_context.raster_addresser
    mask_path = raster_addresser.get_mask_key()
    dem_path = raster_addresser.get_dem_key()
    run_context.manifest.record_static_rasters({"dem": dem_path, "mask": mask_path})
    keys = weather_keys(
        raster_addresser, run_context.target_datetime, run_context.run_type, run_context.cadence
    )

    async def interpolate(
        parameter: SFMSInterpolatedWeatherParameter, output_key: S3Key, processor: RasterProcessor
    ) -> None:
        await interpolate_raster(
            run_context, interpolation_jobs[parameter], parameter, output_key, processor
        )

    await interpolate(
        SFMSInterpolatedWeatherParameter.TEMP,
        keys.temperature,
        TemperatureInterpolator(mask_path, dem_path, build_temperature_field(station_weather)),
    )
    # RH is calculated from the dewpoint and the temperature just interpolated
    await interpolate(
        SFMSInterpolatedWeatherParameter.RH,
        keys.relative_humidity,
        RHInterpolator(
            mask_path,
            dem_path,
            raster_addresser.gdal_path(keys.temperature),
            build_dewpoint_field(station_weather),
        ),
    )
    await interpolate(
        SFMSInterpolatedWeatherParameter.WIND_SPEED,
        keys.wind_speed,
        WindSpeedInterpolator(mask_path, build_wind_speed_field(station_weather)),
    )
    await interpolate(
        SFMSInterpolatedWeatherParameter.WIND_DIRECTION,
        keys.wind_direction,
        WindDirectionInterpolator(mask_path, build_wind_vector_field(station_weather)),
    )
    await interpolate(
        SFMSInterpolatedWeatherParameter.PRECIP,
        keys.precipitation,
        Interpolator(mask_path, build_precipitation_field(station_weather)),
    )
    return keys


async def interpolate_raster(
    run_context: SFMSRunContext,
    job_name: SFMSRunLogJobName,
    parameter: SFMSInterpolatedWeatherParameter | FWIParameter,
    output_key: S3Key,
    processor: RasterProcessor,
) -> None:
    """
    Interpolate one raster as a tracked job of the run, and record it in the manifest once it's
    written, so a later failure still leaves it recorded.

    :param run_context: The run
    :param job_name: Job the interpolation is tracked as
    :param parameter: Parameter the raster is recorded under in the manifest
    :param output_key: Key the raster is written to
    :param processor: Interpolator that writes the raster
    """

    async def _interpolate() -> None:
        s3_key = await processor.process(
            run_context.s3_client, run_context.base_fuel_raster_path, output_key
        )
        logger.info("%s raster: %s", job_name.value, s3_key)

    await run_context.track(job_name, _interpolate)
    run_context.manifest.record_raster_output(parameter, output_key)
