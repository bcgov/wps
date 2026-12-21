"""The primary FBP node: same-day fire behaviour on the date's temporal fuel."""

import logging
from collections.abc import Sequence

from wps_shared.db.models.sfms_run import SFMSRunLogJobName
from wps_shared.geospatial.wps_dataset import multi_wps_dataset_context
from wps_shared.schemas.sfms import SFMSStationWeather
from wps_shared.sfms.raster_addresser import (
    PRIMARY_FBP_PARAMETERS,
    FBPParameter,
    FWIParameter,
    GDALPath,
    S3Key,
    SFMSInterpolatedWeatherParameter,
)
from wps_shared.utils.s3_client import S3Client

from wps_sfms.grass_curing_raster import archive_grass_curing_raster
from wps_sfms.processors.primary_fire_behaviour import PrimaryFireBehaviourProcessor
from wps_sfms.raster_graph.node import Node, Produced
from wps_sfms.raster_inputs import PrimaryFireBehaviourInputs
from wps_sfms.rasters import DerivedRaster, RasterKeys, RasterPaths
from wps_sfms.run_context import SFMSRunContext
from wps_sfms.sfmsng_raster_addresser import SFMSNGRasterAddresser

logger = logging.getLogger(__name__)


class PrimaryFBP(Node):
    """Primary fire behaviour on the date's temporal fuel."""

    name = "primary_fbp"
    writes = PRIMARY_FBP_PARAMETERS
    job_names = (SFMSRunLogJobName.PRIMARY_FBP_CALCULATION,)

    async def produce(
        self,
        run_context: SFMSRunContext,
        reads: RasterPaths,
        writes: RasterKeys,
        station_weather: Sequence[SFMSStationWeather],
    ) -> Produced:
        return Produced(written=await calculate_primary_fbp(run_context, reads, writes))


async def calculate_primary_fbp(
    run_context: SFMSRunContext, reads: RasterPaths, writes: RasterKeys
) -> dict[FBPParameter, S3Key]:
    """
    Calculate the same-day primary FBP products on the date's temporal fuel raster.

    :param run_context: The run's run_context
    :param reads: The temporal fuel, FMC, FFMC, BUI and wind rasters it reads
    :param writes: The key of each FBP raster it writes
    :return: Key of each FBP raster
    """
    addresser = run_context.raster_addresser
    slope_key = addresser.get_slope_key()
    aspect_key = addresser.get_aspect_key()
    run_context.manifest.record_static_rasters({"slope": slope_key, "aspect": aspect_key})

    async def _calculate() -> PrimaryFireBehaviourInputs:
        percent_conifer_path = await _resolve_percent_conifer_path(
            run_context.fuel_type_raster.year, addresser, run_context.s3_client
        )
        run_context.manifest.record_percent_conifer_raster(percent_conifer_path)
        grass_curing_key = await archive_grass_curing_raster(run_context.s3_client, addresser)
        run_context.manifest.record_static_rasters({"grass_curing": grass_curing_key})
        inputs = PrimaryFireBehaviourInputs(
            fuel_key=reads[DerivedRaster.TEMPORAL_FUEL],
            ffmc_key=reads[FWIParameter.FFMC],
            bui_key=reads[FWIParameter.BUI],
            wind_speed_key=reads[SFMSInterpolatedWeatherParameter.WIND_SPEED],
            wind_direction_key=reads[SFMSInterpolatedWeatherParameter.WIND_DIRECTION],
            slope_key=addresser.gdal_path(slope_key),
            aspect_key=addresser.gdal_path(aspect_key),
            percent_conifer_key=percent_conifer_path,
            grass_curing_key=addresser.gdal_path(grass_curing_key),
            fmc_key=reads[DerivedRaster.FMC],
            output_keys={parameter: writes[parameter] for parameter in PRIMARY_FBP_PARAMETERS},
            run_type=run_context.target.run_type,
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
