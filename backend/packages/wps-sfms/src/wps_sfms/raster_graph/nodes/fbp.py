"""The primary FBP node: same-day fire behaviour on the date's temporal fuel."""

import logging

from wps_shared.db.models.sfms_run import SFMSRunLogJobName
from wps_shared.geospatial.wps_dataset import multi_wps_dataset_context
from wps_shared.sfms.raster_addresser import (
    PRIMARY_FBP_PARAMETERS,
    FBPParameter,
    FWIParameter,
    GDALPath,
    S3Key,
    SFMSInterpolatedWeatherParameter,
)
from wps_shared.utils.s3_client import S3Client
from wps_shared.sfms.cadence import Cadence

from wps_sfms.grass_curing_raster import archive_grass_curing_raster
from wps_sfms.processors.primary_fire_behaviour import PrimaryFireBehaviourProcessor
from wps_sfms.raster_graph.node import Node, NodeInputs, Produced
from wps_sfms.raster_inputs import PrimaryFireBehaviourInputs
from wps_sfms.rasters import DerivedRaster, FWIKeys, WeatherKeys
from wps_sfms.run_context import SFMSRunContext
from wps_sfms.sfmsng_raster_addresser import SFMSNGRasterAddresser

logger = logging.getLogger(__name__)


class PrimaryFBP(Node):
    """Primary fire behaviour on the date's temporal fuel."""

    name = "primary_fbp"
    writes = PRIMARY_FBP_PARAMETERS
    job_names = (SFMSRunLogJobName.PRIMARY_FBP_CALCULATION,)

    async def produce(
        self, run_context: SFMSRunContext, cadence: Cadence, inputs: NodeInputs
    ) -> Produced:
        wind = (
            SFMSInterpolatedWeatherParameter.WIND_SPEED,
            SFMSInterpolatedWeatherParameter.WIND_DIRECTION,
        )
        fbp_keys = await calculate_primary_fbp(
            run_context,
            inputs.same_step(DerivedRaster.TEMPORAL_FUEL),
            inputs.same_step(DerivedRaster.FMC),
            {raster: inputs.same_step(raster) for raster in wind},
            {raster: inputs.same_step(raster) for raster in (FWIParameter.FFMC, FWIParameter.BUI)},
        )
        return Produced(written=fbp_keys)


async def calculate_primary_fbp(
    run_context: SFMSRunContext,
    temporal_fuel_key: S3Key,
    fmc_key: S3Key,
    weather_keys: WeatherKeys,
    fwi_keys: FWIKeys,
) -> dict[FBPParameter, S3Key]:
    """
    Calculate the same-day primary FBP products on the date's temporal fuel raster.

    :param run_context: The run's run_context
    :param temporal_fuel_key: The date's temporal fuel raster
    :param fmc_key: The run's FMC raster
    :param weather_keys: The run's weather rasters, of which it reads wind speed and direction
    :param fwi_keys: The run's index rasters, of which it reads FFMC and BUI
    :return: Key of each FBP raster
    """
    raster_addresser = run_context.raster_addresser
    slope_key = raster_addresser.get_slope_key()
    aspect_key = raster_addresser.get_aspect_key()
    run_context.manifest.record_static_rasters({"slope": slope_key, "aspect": aspect_key})

    async def _calculate() -> PrimaryFireBehaviourInputs:
        percent_conifer_path = await _resolve_percent_conifer_path(
            run_context.fuel_type_raster.year, raster_addresser, run_context.s3_client
        )
        run_context.manifest.record_percent_conifer_raster(percent_conifer_path)
        grass_curing_key = await archive_grass_curing_raster(
            run_context.s3_client, raster_addresser
        )
        run_context.manifest.record_static_rasters({"grass_curing": grass_curing_key})
        inputs = raster_addresser.get_primary_fire_behaviour_inputs(
            run_context.target.target_datetime,
            run_context.target.run_type,
            fuel_key=raster_addresser.gdal_path(temporal_fuel_key),
            percent_conifer_key=percent_conifer_path,
            grass_curing_key=raster_addresser.gdal_path(grass_curing_key),
            ffmc_key=raster_addresser.gdal_path(fwi_keys[FWIParameter.FFMC]),
            bui_key=raster_addresser.gdal_path(fwi_keys[FWIParameter.BUI]),
            wind_speed_key=raster_addresser.gdal_path(
                weather_keys[SFMSInterpolatedWeatherParameter.WIND_SPEED]
            ),
            wind_direction_key=raster_addresser.gdal_path(
                weather_keys[SFMSInterpolatedWeatherParameter.WIND_DIRECTION]
            ),
            fmc_key=raster_addresser.gdal_path(fmc_key),
            slope_key=raster_addresser.gdal_path(slope_key),
            aspect_key=raster_addresser.gdal_path(aspect_key),
        )
        await PrimaryFireBehaviourProcessor(run_context.target.target_datetime).process(
            run_context.s3_client, multi_wps_dataset_context, inputs
        )
        return inputs

    inputs = await run_context.track(SFMSRunLogJobName.PRIMARY_FBP_CALCULATION, _calculate)
    return dict(inputs.output_keys)


async def _resolve_percent_conifer_path(
    fuel_raster_year: int,
    raster_addresser: SFMSNGRasterAddresser,
    s3_client: S3Client,
) -> GDALPath:
    """
    Resolve the percent-conifer raster matching the selected fuel-grid year.

    :param fuel_raster_year: Year of the run's base fuel grid
    :param raster_addresser: Addresser naming the raster's key
    :param s3_client: Client the raster is looked up with
    :return: Path of the percent-conifer raster
    """
    key = raster_addresser.get_percent_conifer_key(fuel_raster_year)
    if await s3_client.object_exists(key):
        logger.info("Using percent-conifer raster: %s", key)
        return raster_addresser.gdal_path(key)

    raise RuntimeError(
        f"No percent-conifer raster found for fuel-grid year {fuel_raster_year}: {key}"
    )
