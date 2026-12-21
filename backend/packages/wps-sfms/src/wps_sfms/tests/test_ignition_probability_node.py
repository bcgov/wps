"""Tests for the ignition probability node."""

from unittest.mock import AsyncMock, MagicMock

import pytest
from pytest_mock import MockerFixture
from wps_shared.db.models.sfms_run import SFMSRunLogJobName
from wps_shared.run_type import RunType
from wps_shared.sfms.raster_addresser import FBPParameter, FWIParameter

from wps_sfms.raster_graph.nodes.ignition_probability import calculate_ignition_probability
from wps_sfms.raster_inputs import IgnitionProbabilityInputs
from wps_sfms.rasters import DerivedRaster
from wps_sfms.tests.run_test_utils import FWI_KEYS, a_run

# manifest keys strip this bucket's GDAL prefix
pytestmark = pytest.mark.usefixtures("some_bucket")

GDAL = "/vsis3/some bucket/"
# the GDAL paths the graph hands it: the temporal fuel and every index but FWI
READS = {
    DerivedRaster.TEMPORAL_FUEL: f"{GDAL}fuel.tif",
    **{index: GDAL + key for index, key in FWI_KEYS.items() if index != FWIParameter.FWI},
}
IGNITION_PROBABILITY_KEY = "sfms_ng/forecast/2025/07/04/ignition_probability_20250704.tif"
WRITES = {FBPParameter.IGNITION_PROBABILITY: IGNITION_PROBABILITY_KEY}


@pytest.mark.anyio
async def test_publishes_ignition_probability_as_its_own_tracked_job(
    mocker: MockerFixture, tracked_jobs
):
    processor = mocker.patch(
        "wps_sfms.raster_graph.nodes.ignition_probability.IgnitionProbabilityProcessor"
    ).return_value
    processor.process = AsyncMock()
    run = a_run(run_type=RunType.FORECAST)

    written = await calculate_ignition_probability(run, READS, WRITES)

    processor.process.assert_awaited_once()
    assert processor.process.await_args.args[0] is run.s3_client
    assert processor.process.await_args.args[2] == IgnitionProbabilityInputs(
        fuel_key=f"{GDAL}fuel.tif",
        ffmc_key=GDAL + FWI_KEYS[FWIParameter.FFMC],
        dmc_key=GDAL + FWI_KEYS[FWIParameter.DMC],
        dc_key=GDAL + FWI_KEYS[FWIParameter.DC],
        isi_key=GDAL + FWI_KEYS[FWIParameter.ISI],
        bui_key=GDAL + FWI_KEYS[FWIParameter.BUI],
        output_key=IGNITION_PROBABILITY_KEY,
        run_type=RunType.FORECAST,
    )
    assert tracked_jobs == [SFMSRunLogJobName.IGNITION_PROBABILITY_CALCULATION]
    assert written == WRITES
    # the raster graph traces a node's outputs once it's produced them
    assert run.manifest.output.fbp == {}


@pytest.mark.anyio
async def test_a_failure_is_recorded_as_the_runs_failed_step(mocker: MockerFixture, tracked_jobs):
    processor = mocker.patch(
        "wps_sfms.raster_graph.nodes.ignition_probability.IgnitionProbabilityProcessor"
    ).return_value
    processor.process = AsyncMock(side_effect=RuntimeError("ignition probability failed"))
    run = a_run(addresser=MagicMock())

    with pytest.raises(RuntimeError, match="ignition probability failed"):
        await calculate_ignition_probability(run, READS, WRITES)

    assert tracked_jobs == [SFMSRunLogJobName.IGNITION_PROBABILITY_CALCULATION]
    assert run.manifest.failed_step == SFMSRunLogJobName.IGNITION_PROBABILITY_CALCULATION.value
    assert run.manifest.output.fbp == {}
