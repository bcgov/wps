"""The ignition probability node: same-day Wildfire Ignition Probability on the date's temporal
fuel."""

from wps_shared.db.models.sfms_run import SFMSRunLogJobName
from wps_shared.geospatial.wps_dataset import multi_wps_dataset_context
from wps_shared.sfms.cadence import Cadence
from wps_shared.sfms.raster_addresser import FBPParameter, FWIParameter, S3Key

from wps_sfms.processors.ignition_probability import IgnitionProbabilityProcessor
from wps_sfms.raster_graph.node import Node, NodeInputs, Produced
from wps_sfms.raster_inputs import IgnitionProbabilityInputs
from wps_sfms.rasters import DerivedRaster, FWIKeys
from wps_sfms.run_context import SFMSRunContext

# every index but FWI
INDEX_INPUTS = (
    FWIParameter.FFMC,
    FWIParameter.DMC,
    FWIParameter.DC,
    FWIParameter.ISI,
    FWIParameter.BUI,
)


class IgnitionProbability(Node):
    """
    Wildfire Ignition Probability on the date's temporal fuel. It's not a CFFDRS output and reads
    none of primary FBP's other inputs, so it's its own node and tracked job.
    """

    name = "ignition_probability"
    writes = (FBPParameter.IGNITION_PROBABILITY,)
    job_names = (SFMSRunLogJobName.IGNITION_PROBABILITY_CALCULATION,)

    async def produce(
        self, run_context: SFMSRunContext, cadence: Cadence, inputs: NodeInputs
    ) -> Produced:
        output_key = await calculate_ignition_probability(
            run_context,
            inputs.same_step(DerivedRaster.TEMPORAL_FUEL),
            {raster: inputs.same_step(raster) for raster in INDEX_INPUTS},
        )
        return Produced(written={FBPParameter.IGNITION_PROBABILITY: output_key})


async def calculate_ignition_probability(
    run_context: SFMSRunContext, temporal_fuel_key: S3Key, fwi_keys: FWIKeys
) -> S3Key:
    """
    Calculate and publish the date's Wildfire Ignition Probability on its temporal fuel raster.

    :param run_context: The run's run_context
    :param temporal_fuel_key: The date's temporal fuel raster
    :param fwi_keys: The run's index rasters, of which it reads every index but FWI
    :return: Key of the ignition probability raster
    """
    raster_addresser = run_context.raster_addresser

    async def _calculate() -> IgnitionProbabilityInputs:
        inputs = raster_addresser.get_ignition_probability_inputs(
            run_context.target.target_datetime,
            run_context.target.run_type,
            fuel_key=raster_addresser.gdal_path(temporal_fuel_key),
            index_keys=fwi_keys,
        )
        await IgnitionProbabilityProcessor().process(
            run_context.s3_client, multi_wps_dataset_context, inputs
        )
        return inputs

    inputs = await run_context.track(SFMSRunLogJobName.IGNITION_PROBABILITY_CALCULATION, _calculate)
    return inputs.output_key
