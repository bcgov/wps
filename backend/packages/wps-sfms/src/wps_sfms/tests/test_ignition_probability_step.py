"""Tests for the SFMS ignition probability step."""

from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest
from pytest_mock import MockerFixture
from wps_shared.db.models.sfms_run import SFMSRunLogJobName
from wps_shared.run_type import RunType

from wps_sfms.ignition_probability_step import calculate_ignition_probability
from wps_sfms.tests.run_test_utils import FWI_KEYS, a_run

# manifest keys strip this bucket's GDAL prefix
pytestmark = pytest.mark.usefixtures("some_bucket")

FUEL_PATH = "/vsis3/some bucket/fuel.tif"
IGNITION_PROBABILITY_KEY = "sfms_ng/actual/2025/07/04/ignition_probability_20250704.tif"


def an_addresser() -> MagicMock:
    addresser = MagicMock()
    addresser.get_ignition_probability_inputs.return_value = MagicMock(
        output_key=IGNITION_PROBABILITY_KEY
    )
    return addresser


@pytest.mark.anyio
async def test_step_publishes_ignition_probability_as_its_own_tracked_job(
    mocker: MockerFixture, tracked_jobs
):
    addresser = an_addresser()
    s3_client = MagicMock()
    processor = mocker.patch(
        "wps_sfms.ignition_probability_step.IgnitionProbabilityProcessor"
    ).return_value
    processor.process = AsyncMock()
    run = a_run(addresser=addresser, s3_client=s3_client)

    await calculate_ignition_probability(run, FUEL_PATH, FWI_KEYS)

    # handed every index raster, of which the processor picks the ones its equations read
    addresser.get_ignition_probability_inputs.assert_called_once_with(
        datetime(2025, 7, 4, 20, tzinfo=timezone.utc),
        RunType.ACTUAL,
        fuel_key=FUEL_PATH,
        index_keys=FWI_KEYS,
    )
    processor.process.assert_awaited_once()
    assert processor.process.await_args.args[0] is s3_client
    assert processor.process.await_args.args[2] is (
        addresser.get_ignition_probability_inputs.return_value
    )
    assert tracked_jobs == [SFMSRunLogJobName.IGNITION_PROBABILITY_CALCULATION]
    assert run.manifest.output.fbp == {"ignition_probability": IGNITION_PROBABILITY_KEY}


@pytest.mark.anyio
async def test_a_failure_is_sent_to_chatops_and_leaves_the_run_successful(
    mocker: MockerFixture, tracked_jobs
):
    processor = mocker.patch(
        "wps_sfms.ignition_probability_step.IgnitionProbabilityProcessor"
    ).return_value
    processor.process = AsyncMock(side_effect=RuntimeError("ignition probability failed"))
    chatops = mocker.patch("wps_sfms.ignition_probability_step.send_chatops_notification")
    run = a_run(addresser=an_addresser())

    await calculate_ignition_probability(run, FUEL_PATH, FWI_KEYS)

    assert tracked_jobs == [SFMSRunLogJobName.IGNITION_PROBABILITY_CALCULATION]
    assert run.manifest.failed_step is None
    assert run.manifest.output.fbp == {}
    chatops.assert_called_once()
    message, error = chatops.call_args.args
    assert message == "Could not generate SFMS ignition probability raster for actual 2025-07-04"
    assert str(error) == "ignition probability failed"
    assert chatops.call_args.kwargs == {"severity": "warning"}
