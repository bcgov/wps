"""The weather node: temperature, RH, wind and precipitation interpolated from stations."""

import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from wps_shared.db.models.sfms_run import SFMSRunLogJobName
from wps_shared.schemas.sfms import SFMSStationWeather
from wps_shared.sfms.raster_addresser import (
    FWIParameter,
    S3Key,
    SFMSInterpolatedWeatherParameter,
)
from wps_shared.sfms.cadence import Cadence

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
from wps_sfms.raster_graph.node import Node, NodeInputs, Produced
from wps_sfms.rasters import WeatherKeys
from wps_sfms.run_context import SFMSRunContext

logger = logging.getLogger(__name__)

WeatherJobs = Mapping[SFMSInterpolatedWeatherParameter, SFMSRunLogJobName]
"""The job each weather parameter's interpolation is tracked as."""


@dataclass(frozen=True, kw_only=True, eq=False)
class Weather(Node):
    """Weather interpolated from station observations, at the graph's cadence."""

    interpolation_jobs: WeatherJobs
    """The job each weather parameter's interpolation is tracked as."""
    name = "weather"
    writes = tuple(SFMSInterpolatedWeatherParameter)

    @property
    def job_names(self) -> tuple[SFMSRunLogJobName, ...]:
        return tuple(self.interpolation_jobs.values())

    async def produce(
        self, run_context: SFMSRunContext, cadence: Cadence, inputs: NodeInputs
    ) -> Produced:
        weather_keys = await interpolate_weather(
            run_context, inputs.station_weather, cadence, self.interpolation_jobs
        )
        return Produced(written=weather_keys)


async def interpolate_raster(
    run_context: SFMSRunContext,
    job_name: SFMSRunLogJobName,
    parameter: SFMSInterpolatedWeatherParameter | FWIParameter,
    output_key: S3Key,
    processor: RasterProcessor,
) -> S3Key:
    """
    Interpolate one raster as a tracked job of the run.

    :param run_context: The run's run_context
    :param job_name: Job the interpolation is logged under
    :param parameter: Parameter the raster is recorded under in the manifest
    :param output_key: Key the raster is written to
    :param processor: Interpolator that writes the raster
    :return: Key of the interpolated raster
    """

    async def _interpolate() -> None:
        s3_key = await processor.process(
            run_context.s3_client, run_context.base_fuel_raster_path, output_key
        )
        logger.info("%s raster: %s", job_name.value, s3_key)

    await run_context.track(job_name, _interpolate)
    return output_key


async def interpolate_weather(
    run_context: SFMSRunContext,
    station_weather: Sequence[SFMSStationWeather],
    cadence: Cadence,
    interpolation_jobs: WeatherJobs,
) -> WeatherKeys:
    """
    Interpolate the run's weather rasters from its station weather.

    :param run_context: The run's run_context
    :param station_weather: The run's station weather
    :param cadence: Whether the weather is daily or hourly, which sets its raster keys
    :param interpolation_jobs: The job each weather raster's interpolation is tracked as
    :return: Keys of the temperature, RH, wind speed, wind direction and precipitation rasters
    """
    target = run_context.target
    raster_addresser = run_context.raster_addresser
    mask_path = raster_addresser.get_mask_key()
    dem_path = raster_addresser.get_dem_key()
    run_context.manifest.record_static_rasters({"dem": dem_path, "mask": mask_path})

    async def interpolate(
        param: SFMSInterpolatedWeatherParameter, processor: RasterProcessor
    ) -> S3Key:
        output_key = raster_addresser.get_weather_key(
            target.target_datetime, param, target.run_type, cadence
        )
        return await interpolate_raster(
            run_context, interpolation_jobs[param], param, output_key, processor
        )

    temp_key = await interpolate(
        SFMSInterpolatedWeatherParameter.TEMP,
        TemperatureInterpolator(mask_path, dem_path, build_temperature_field(station_weather)),
    )
    # RH is calculated from the dewpoint and the temperature just interpolated
    rh_key = await interpolate(
        SFMSInterpolatedWeatherParameter.RH,
        RHInterpolator(
            mask_path,
            dem_path,
            raster_addresser.gdal_path(temp_key),
            build_dewpoint_field(station_weather),
        ),
    )
    wind_speed_key = await interpolate(
        SFMSInterpolatedWeatherParameter.WIND_SPEED,
        WindSpeedInterpolator(mask_path, build_wind_speed_field(station_weather)),
    )
    wind_direction_key = await interpolate(
        SFMSInterpolatedWeatherParameter.WIND_DIRECTION,
        WindDirectionInterpolator(mask_path, build_wind_vector_field(station_weather)),
    )
    precip_key = await interpolate(
        SFMSInterpolatedWeatherParameter.PRECIP,
        Interpolator(mask_path, build_precipitation_field(station_weather)),
    )
    return {
        SFMSInterpolatedWeatherParameter.TEMP: temp_key,
        SFMSInterpolatedWeatherParameter.RH: rh_key,
        SFMSInterpolatedWeatherParameter.WIND_SPEED: wind_speed_key,
        SFMSInterpolatedWeatherParameter.WIND_DIRECTION: wind_direction_key,
        SFMSInterpolatedWeatherParameter.PRECIP: precip_key,
    }
