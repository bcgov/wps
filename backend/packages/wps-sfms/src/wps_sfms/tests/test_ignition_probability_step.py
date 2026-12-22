"""Tests for the ignition probability step."""

from unittest.mock import AsyncMock, MagicMock

import pytest
from pytest_mock import MockerFixture
from wps_shared.db.models.sfms_run import SFMSRunLogJobName
from wps_shared.run_type import RunType
from wps_shared.sfms.raster_addresser import FBPParameter, FWIParameter

from wps_sfms.raster_inputs import IgnitionProbabilityInputs
from wps_sfms.sfmsng_raster_addresser import SFMSNGRasterAddresser
from wps_sfms.steps.ignition_probability import calculate_ignition_probability
from wps_sfms.tests.run_test_utils import FWI_KEYS, a_run

# manifest keys strip this bucket's GDAL prefix
pytestmark = pytest.mark.usefixtures("some_bucket")

GDAL = "/vsis3/some bucket/"
IGNITION_PROBABILITY_KEY = "sfms_ng/forecast/2025/07/04/ignition_probability_20250704.tif"


async def calculate(run):
    """Ignition probability from the temporal fuel and every index but FWI."""
    return await calculate_ignition_probability(
        run,
        "fuel.tif",
        FWI_KEYS[FWIParameter.FFMC],
        FWI_KEYS[FWIParameter.DMC],
        FWI_KEYS[FWIParameter.DC],
        FWI_KEYS[FWIParameter.ISI],
        FWI_KEYS[FWIParameter.BUI],
    )


@pytest.mark.anyio
async def test_publishes_ignition_probability_as_its_own_tracked_job(
    mocker: MockerFixture, tracked_jobs
):
    processor = mocker.patch(
        "wps_sfms.steps.ignition_probability.IgnitionProbabilityProcessor"
    ).return_value
    processor.process = AsyncMock()
    run = a_run(run_type=RunType.FORECAST, addresser=MagicMock(wraps=SFMSNGRasterAddresser()))

    ignition_probability = await calculate(run)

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
    assert ignition_probability == IGNITION_PROBABILITY_KEY
    assert run.manifest.output.fbp == {
        FBPParameter.IGNITION_PROBABILITY.value: IGNITION_PROBABILITY_KEY
    }


@pytest.mark.anyio
async def test_a_failure_is_recorded_as_the_runs_failed_step(mocker: MockerFixture, tracked_jobs):
    processor = mocker.patch(
        "wps_sfms.steps.ignition_probability.IgnitionProbabilityProcessor"
    ).return_value
    processor.process = AsyncMock(side_effect=RuntimeError("ignition probability failed"))
    run = a_run(addresser=MagicMock(wraps=SFMSNGRasterAddresser()))

    with pytest.raises(RuntimeError, match="ignition probability failed"):
        await calculate(run)

    assert tracked_jobs == [SFMSRunLogJobName.IGNITION_PROBABILITY_CALCULATION]
    assert run.manifest.failed_step == SFMSRunLogJobName.IGNITION_PROBABILITY_CALCULATION.value
    assert run.manifest.output.fbp == {}
