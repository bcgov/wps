"""The foliar moisture content step: FMC from static rasters, shared by every run on a date."""

from wps_shared.db.models.sfms_run import SFMSRunLogJobName
from wps_shared.geospatial.wps_dataset import multi_wps_dataset_context
from wps_shared.sfms.raster_addresser import S3Key

from wps_sfms.processors.foliar_moisture_content import FoliarMoistureContentProcessor
from wps_sfms.raster_inputs import FoliarMoistureContentInputs
from wps_sfms.run_context import SFMSRunContext


async def calculate_fmc(run_context: SFMSRunContext) -> S3Key:
    """
    The date's FMC, from static rasters on the base fuel grid. It depends on the date alone, so
    the first run on a date calculates it and later runs reuse it.

    :param run_context: The run
    :return: Key of the date's FMC raster, written by this run or reused from an earlier one
    """
    target_date = run_context.target_datetime.date()
    addresser = run_context.raster_addresser
    elevation_key = addresser.get_elevation_key()
    latitude_key = addresser.get_latitude_key()
    longitude_key = addresser.get_longitude_key()
    fmc_inputs = FoliarMoistureContentInputs(
        fuel_key=run_context.base_fuel_raster_path,
        elevation_key=addresser.gdal_path(elevation_key),
        latitude_key=addresser.gdal_path(latitude_key),
        longitude_key=addresser.gdal_path(longitude_key),
        output_keys={target_date: addresser.get_fmc_key(target_date)},
    )
    # each forecast date reopens the static rasters; batch dates in one processor call
    # if FMC time matters
    fmc_keys = await run_context.track(
        SFMSRunLogJobName.FOLIAR_MOISTURE_CONTENT,
        lambda: FoliarMoistureContentProcessor(addresser).process(
            run_context.s3_client, multi_wps_dataset_context, fmc_inputs
        ),
    )
    if target_date in fmc_keys.reused_keys:
        fmc_key = fmc_keys.reused_keys[target_date]
        run_context.manifest.record_reused_fmc_raster(fmc_key)
        return fmc_key
    fmc_key = fmc_keys.processed_keys[target_date]
    run_context.manifest.record_fmc_raster(fmc_key)
    run_context.manifest.record_fmc_static_inputs(elevation_key, latitude_key, longitude_key)
    return fmc_key
