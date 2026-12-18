"""The foliar moisture content node: FMC from static rasters, shared by every run on a date."""

from wps_shared.db.models.sfms_run import SFMSRunLogJobName
from wps_shared.geospatial.wps_dataset import multi_wps_dataset_context
from wps_shared.sfms.cadence import Cadence

from wps_sfms.processors.foliar_moisture_content import FoliarMoistureContentProcessor
from wps_sfms.raster_graph.node import Node, NodeInputs, Produced
from wps_sfms.rasters import DerivedRaster
from wps_sfms.run_context import SFMSRunContext


class FoliarMoistureContent(Node):
    """Foliar moisture content, from static rasters on the base fuel grid."""

    name = "fmc"
    writes = (DerivedRaster.FMC,)
    job_names = (SFMSRunLogJobName.FOLIAR_MOISTURE_CONTENT,)

    async def produce(
        self, run_context: SFMSRunContext, cadence: Cadence, inputs: NodeInputs
    ) -> Produced:
        return await calculate_fmc(run_context)


async def calculate_fmc(run_context: SFMSRunContext) -> Produced:
    """
    Ensure the FMC raster for the run's date, from static rasters on the base fuel grid.

    :param run_context: The run's run_context
    :return: The FMC raster, written by this run or reused from the first run on the date
    """
    target_date = run_context.target.target_datetime.date()
    fmc_inputs = run_context.raster_addresser.get_fmc_inputs(
        [target_date], run_context.base_fuel_raster_path
    )
    # each forecast date reopens the static rasters; batch dates in one processor call
    # if FMC time matters
    fmc_keys = await run_context.track(
        SFMSRunLogJobName.FOLIAR_MOISTURE_CONTENT,
        lambda: FoliarMoistureContentProcessor(run_context.raster_addresser).process(
            run_context.s3_client, multi_wps_dataset_context, fmc_inputs
        ),
    )
    # only the first run to process a date calculates its FMC; later runs reuse it
    if target_date in fmc_keys.reused_keys:
        return Produced(reused={DerivedRaster.FMC: fmc_keys.reused_keys[target_date]})
    return Produced(written={DerivedRaster.FMC: fmc_keys.processed_keys[target_date]})
