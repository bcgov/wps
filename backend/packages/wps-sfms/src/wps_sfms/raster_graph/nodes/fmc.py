"""The foliar moisture content node: FMC from static rasters, shared by every run on a date."""

from wps_shared.db.models.sfms_run import SFMSRunLogJobName
from wps_shared.geospatial.wps_dataset import multi_wps_dataset_context
from wps_shared.sfms.raster_addresser import S3Key

from wps_sfms.processors.foliar_moisture_content import FoliarMoistureContentProcessor
from wps_sfms.raster_graph.graph import StepKeys
from wps_sfms.raster_graph.node import Node, NodeInputs, Produced
from wps_sfms.rasters import DerivedRaster, Raster
from wps_sfms.run_context import SFMSRunContext


class FoliarMoistureContent(Node):
    """Foliar moisture content, from static rasters on the base fuel grid."""

    name = "fmc"
    writes = (DerivedRaster.FMC,)
    job_names = (SFMSRunLogJobName.FOLIAR_MOISTURE_CONTENT,)

    def planned_output_key(self, raster: Raster, step_keys: StepKeys) -> S3Key | None:
        # FMC depends on the date alone, so it's shared by every run on the date
        return step_keys.raster_addresser.get_fmc_key(step_keys.target_datetime.date())

    async def produce(self, inputs: NodeInputs) -> Produced:
        return await calculate_fmc(inputs.run_context)


async def calculate_fmc(context: SFMSRunContext) -> Produced:
    """
    Ensure the FMC raster for the run's date, from static rasters on the base fuel grid.

    :param context: The run's context
    :return: The FMC raster, written by this run or reused from the first run on the date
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
        return Produced(reused={DerivedRaster.FMC: fmc_keys.reused_keys[target_date]})
    # only a run that calculates FMC reads its static inputs
    context.manifest.record_fmc_static_inputs(fmc_inputs)
    return Produced(written={DerivedRaster.FMC: fmc_keys.processed_keys[target_date]})
