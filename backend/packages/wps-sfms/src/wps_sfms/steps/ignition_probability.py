"""The ignition probability step: same-day Wildfire Ignition Probability on the date's temporal
fuel."""

from wps_shared.db.models.sfms_run import SFMSRunLogJobName
from wps_shared.geospatial.wps_dataset import multi_wps_dataset_context
from wps_shared.sfms.raster_addresser import FBPParameter, S3Key

from wps_sfms.processors.ignition_probability import IgnitionProbabilityProcessor
from wps_sfms.raster_inputs import IgnitionProbabilityInputs
from wps_sfms.run_context import SFMSRunContext


async def calculate_ignition_probability(
    run_context: SFMSRunContext,
    temporal_fuel: S3Key,
    ffmc: S3Key,
    dmc: S3Key,
    dc: S3Key,
    isi: S3Key,
    bui: S3Key,
) -> S3Key:
    """
    Calculate the date's Wildfire Ignition Probability on its temporal fuel, from every FWI index
    but FWI. It's not a CFFDRS output and reads none of primary FBP's other inputs, so it's its
    own tracked job.

    :return: Key of the ignition probability raster
    """
    addresser = run_context.raster_addresser
    inputs = IgnitionProbabilityInputs(
        fuel_key=addresser.gdal_path(temporal_fuel),
        ffmc_key=addresser.gdal_path(ffmc),
        dmc_key=addresser.gdal_path(dmc),
        dc_key=addresser.gdal_path(dc),
        isi_key=addresser.gdal_path(isi),
        bui_key=addresser.gdal_path(bui),
        output_key=addresser.get_fbp_key(
            run_context.target_datetime, FBPParameter.IGNITION_PROBABILITY, run_context.run_type
        ),
        run_type=run_context.run_type,
    )
    await run_context.track(
        SFMSRunLogJobName.IGNITION_PROBABILITY_CALCULATION,
        lambda: IgnitionProbabilityProcessor().process(
            run_context.s3_client, multi_wps_dataset_context, inputs
        ),
    )
    run_context.manifest.record_raster_output(FBPParameter.IGNITION_PROBABILITY, inputs.output_key)
    return inputs.output_key
