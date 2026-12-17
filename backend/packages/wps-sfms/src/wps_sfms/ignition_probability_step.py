"""The ignition probability step of an SFMS run."""

from wps_shared.db.models.sfms_run import SFMSRunLogJobName
from wps_shared.geospatial.wps_dataset import multi_wps_dataset_context
from wps_shared.sfms.raster_addresser import FBPParameter, GDALPath

from wps_sfms.processors.ignition_probability import IgnitionProbabilityProcessor
from wps_sfms.raster_inputs import IgnitionProbabilityInputs
from wps_sfms.run_context import FWIKeys, SFMSRunContext


async def calculate_ignition_probability(
    context: SFMSRunContext,
    temporal_fuel_path: GDALPath,
    fwi_keys: FWIKeys,
) -> None:
    """
    Calculate and publish the date's Wildfire Ignition Probability on its temporal fuel raster.

    Ignition probability is not a CFFDRS output and reads none of primary FBP's other inputs, so
    it runs as its own tracked job.

    :param context: The run's context
    :param temporal_fuel_path: The date's temporal fuel raster
    :param fwi_keys: The run's index rasters, of which it reads every index but FWI
    """

    async def _calculate() -> IgnitionProbabilityInputs:
        inputs = context.raster_addresser.get_ignition_probability_inputs(
            context.datetime_to_process,
            context.run_type,
            fuel_key=temporal_fuel_path,
            index_keys=fwi_keys,
        )
        await IgnitionProbabilityProcessor().process(
            context.s3_client, multi_wps_dataset_context, inputs
        )
        return inputs

    inputs = await context.track(SFMSRunLogJobName.IGNITION_PROBABILITY_CALCULATION, _calculate)
    context.manifest.record_raster_output(FBPParameter.IGNITION_PROBABILITY, inputs.output_key)
