"""The ignition probability node: same-day Wildfire Ignition Probability on the date's temporal
fuel."""

from collections.abc import Sequence

from wps_shared.db.models.sfms_run import SFMSRunLogJobName
from wps_shared.geospatial.wps_dataset import multi_wps_dataset_context
from wps_shared.schemas.sfms import SFMSStationWeather
from wps_shared.sfms.raster_addresser import FBPParameter, FWIParameter, S3Key

from wps_sfms.processors.ignition_probability import IgnitionProbabilityProcessor
from wps_sfms.raster_graph.node import Node, Produced
from wps_sfms.raster_inputs import IgnitionProbabilityInputs
from wps_sfms.rasters import DerivedRaster, RasterKeys, RasterPaths
from wps_sfms.run_context import SFMSRunContext


class IgnitionProbability(Node):
    """
    Wildfire Ignition Probability on the date's temporal fuel. It's not a CFFDRS output and reads
    none of primary FBP's other inputs, so it's its own node and tracked job.
    """

    name = "ignition_probability"
    writes = (FBPParameter.IGNITION_PROBABILITY,)
    job_names = (SFMSRunLogJobName.IGNITION_PROBABILITY_CALCULATION,)

    async def produce(
        self,
        run_context: SFMSRunContext,
        reads: RasterPaths,
        writes: RasterKeys,
        station_weather: Sequence[SFMSStationWeather],
    ) -> Produced:
        return Produced(written=await calculate_ignition_probability(run_context, reads, writes))


async def calculate_ignition_probability(
    run_context: SFMSRunContext, reads: RasterPaths, writes: RasterKeys
) -> dict[FBPParameter, S3Key]:
    """
    Calculate and publish the date's Wildfire Ignition Probability on its temporal fuel raster,
    from every FWI index but FWI.

    :param run_context: The run's run_context
    :param reads: The temporal fuel and index rasters it reads
    :param writes: The key of the ignition probability raster
    :return: Key of the ignition probability raster
    """
    inputs = IgnitionProbabilityInputs(
        fuel_key=reads[DerivedRaster.TEMPORAL_FUEL],
        ffmc_key=reads[FWIParameter.FFMC],
        dmc_key=reads[FWIParameter.DMC],
        dc_key=reads[FWIParameter.DC],
        isi_key=reads[FWIParameter.ISI],
        bui_key=reads[FWIParameter.BUI],
        output_key=writes[FBPParameter.IGNITION_PROBABILITY],
        run_type=run_context.target.run_type,
    )
    await run_context.track(
        SFMSRunLogJobName.IGNITION_PROBABILITY_CALCULATION,
        lambda: IgnitionProbabilityProcessor().process(
            run_context.s3_client, multi_wps_dataset_context, inputs
        ),
    )
    return {FBPParameter.IGNITION_PROBABILITY: inputs.output_key}
