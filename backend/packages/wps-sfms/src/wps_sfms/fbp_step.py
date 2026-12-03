"""The primary fire behaviour prediction step of an SFMS run."""

import logging

from wps_shared.chatops_notification import send_chatops_notification
from wps_shared.db.models.sfms_run import SFMSRunLogJobName
from wps_shared.geospatial.wps_dataset import multi_wps_dataset_context
from wps_shared.sfms.raster_addresser import (
    FBPParameter,
    FWIParameter,
    GDALPath,
    S3Key,
    SFMSInterpolatedWeatherParameter,
)
from wps_shared.utils.s3_client import S3Client

from wps_sfms.grass_curing_raster import archive_grass_curing_raster
from wps_sfms.processors.primary_fire_behaviour import PrimaryFireBehaviourProcessor
from wps_sfms.processors.ignition_probability import (
    IGNITION_PROBABILITY_INDEX_PARAMETERS,
    publish_ignition_probability,
)
from wps_sfms.run_context import FWIKeys, SFMSRunContext, WeatherKeys
from wps_sfms.sfmsng_raster_addresser import SFMSNGRasterAddresser

logger = logging.getLogger(__name__)


async def calculate_primary_fbp(
    context: SFMSRunContext,
    temporal_fuel_path: GDALPath,
    fmc_key: S3Key,
    weather_keys: WeatherKeys,
    fwi_keys: FWIKeys,
) -> None:
    """
    Calculate the same-day primary FBP products and ignition probability on the date's temporal
    fuel raster.

    Wildfire Ignition Probability is not a CFFDRS output, so it runs as its own tracked job after
    the primary calculation. An ignition probability failure is logged and leaves the run
    successful.

    :param context: The run's context
    :param temporal_fuel_path: The date's temporal fuel raster
    :param fmc_key: The run's FMC raster
    :param weather_keys: The run's weather rasters, of which it reads wind speed and direction
    :param fwi_keys: The run's index rasters, of which primary FBP reads FFMC and BUI, and
        ignition probability reads every index but FWI
    """
    raster_addresser = context.raster_addresser
    slope_key = raster_addresser.get_slope_key()
    aspect_key = raster_addresser.get_aspect_key()
    ignition_probability_key = raster_addresser.get_fbp_key(
        context.datetime_to_process, FBPParameter.IGNITION_PROBABILITY, context.run_type
    )
    context.manifest.record_static_rasters({"slope": slope_key, "aspect": aspect_key})

    async def _calculate() -> None:
        percent_conifer_path = await _resolve_percent_conifer_path(
            context.fuel_type_raster.year, raster_addresser, context.s3_client
        )
        context.manifest.record_percent_conifer_raster(percent_conifer_path)
        grass_curing_key = await archive_grass_curing_raster(context.s3_client, raster_addresser)
        context.manifest.record_static_rasters({"grass_curing": grass_curing_key})
        inputs = raster_addresser.get_primary_fire_behaviour_inputs(
            context.datetime_to_process,
            context.run_type,
            fuel_key=temporal_fuel_path,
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
        await PrimaryFireBehaviourProcessor(context.datetime_to_process).process(
            context.s3_client, multi_wps_dataset_context, inputs
        )
        # recorded before ignition probability runs, so the manifest lists the primary rasters even
        # if ignition probability fails
        for parameter, output_key in inputs.output_keys.items():
            context.manifest.record_raster_output(parameter, output_key)

    await context.track(SFMSRunLogJobName.PRIMARY_FBP_CALCULATION, _calculate)

    async def _calculate_ignition_probability() -> None:
        await publish_ignition_probability(
            context.s3_client,
            multi_wps_dataset_context,
            temporal_fuel_path,
            {
                parameter: raster_addresser.gdal_path(fwi_keys[parameter])
                for parameter in IGNITION_PROBABILITY_INDEX_PARAMETERS
            },
            ignition_probability_key,
        )
        context.manifest.record_raster_output(
            FBPParameter.IGNITION_PROBABILITY, ignition_probability_key
        )

    try:
        await context.track(
            SFMSRunLogJobName.IGNITION_PROBABILITY_CALCULATION,
            _calculate_ignition_probability,
            fails_run=False,
        )
    except Exception as error:
        # the tracked job has already logged the error with its traceback
        message = (
            "Encountered error publishing SFMS ignition probability for "
            f"{context.datetime_to_process.date()}"
        )
        logger.warning("%s; the primary FBP outputs are unaffected", message)
        send_chatops_notification(message, error)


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
