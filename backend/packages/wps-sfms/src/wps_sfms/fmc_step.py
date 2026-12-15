"""The foliar moisture content step of an SFMS run."""

from wps_shared.db.models.sfms_run import SFMSRunLogJobName
from wps_shared.geospatial.wps_dataset import multi_wps_dataset_context

from wps_sfms.processors.foliar_moisture_content import FoliarMoistureContentProcessor
from wps_sfms.run_context import ResolvedRaster, SFMSRunContext


async def calculate_fmc(context: SFMSRunContext) -> ResolvedRaster:
    """
    Ensure the FMC raster for the run's date, from static rasters on the base fuel grid.

    :param context: The run's context
    :return: Key of the FMC raster, and whether an earlier run's was reused
    """
    target_date = context.datetime_to_process.date()
    fmc_inputs = context.raster_addresser.get_fmc_inputs(
        [target_date], context.base_fuel_raster_path
    )
    # each forecast date reopens the static rasters; batch dates in one processor call
    # if FMC time matters
    fmc_keys = await context.track(
        SFMSRunLogJobName.FOLIAR_MOISTURE_CONTENT,
        lambda: FoliarMoistureContentProcessor(context.raster_addresser).process(
            context.s3_client, multi_wps_dataset_context, fmc_inputs
        ),
    )
    # only the first run to process a date calculates its FMC; later runs reuse it
    if target_date in fmc_keys.reused_keys:
        return ResolvedRaster(fmc_keys.reused_keys[target_date], reused=True)
    # only a run that calculates FMC reads its static inputs
    context.manifest.record_fmc_static_inputs(fmc_inputs)
    return ResolvedRaster(fmc_keys.processed_keys[target_date], reused=False)
