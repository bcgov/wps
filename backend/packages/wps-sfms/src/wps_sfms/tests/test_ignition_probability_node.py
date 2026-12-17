"""Tests for the ignition probability node."""

from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest
from pytest_mock import MockerFixture
from wps_shared.db.models.sfms_run import SFMSRunLogJobName
from wps_shared.run_type import RunType

from wps_sfms.raster_graph.nodes.ignition_probability import (
    INDEX_INPUTS,
    calculate_ignition_probability,
)
from wps_sfms.tests.run_test_utils import FWI_KEYS, a_run

# manifest keys strip this bucket's GDAL prefix
pytestmark = pytest.mark.usefixtures("some_bucket")

INDEX_KEYS = {raster: FWI_KEYS[raster] for raster in INDEX_INPUTS}
IGNITION_PROBABILITY_KEY = "sfms_ng/actual/2025/07/04/ignition_probability_20250704.tif"


def an_addresser() -> MagicMock:
    addresser = MagicMock()
    addresser.gdal_path.side_effect = lambda key: f"/vsis3/some bucket/{key}"
    addresser.get_ignition_probability_inputs.return_value = MagicMock(
        output_key=IGNITION_PROBABILITY_KEY
    )
    return addresser


@pytest.mark.anyio
async def test_publishes_ignition_probability_as_its_own_tracked_job(
    mocker: MockerFixture, tracked_jobs
):
    addresser = an_addresser()
    s3_client = MagicMock()
    processor = mocker.patch(
        "wps_sfms.raster_graph.nodes.ignition_probability.IgnitionProbabilityProcessor"
    ).return_value
    processor.process = AsyncMock()
    run = a_run(addresser=addresser, s3_client=s3_client)

    output_key = await calculate_ignition_probability(run, "fuel.tif", INDEX_KEYS)

    addresser.get_ignition_probability_inputs.assert_called_once_with(
        datetime(2025, 7, 4, 20, tzinfo=timezone.utc),
        RunType.ACTUAL,
        fuel_key="/vsis3/some bucket/fuel.tif",
        index_keys=INDEX_KEYS,
    )
    processor.process.assert_awaited_once()
    assert processor.process.await_args.args[0] is s3_client
    assert processor.process.await_args.args[2] is (
        addresser.get_ignition_probability_inputs.return_value
    )
    assert tracked_jobs == [SFMSRunLogJobName.IGNITION_PROBABILITY_CALCULATION]
    assert output_key == IGNITION_PROBABILITY_KEY
    # the raster graph traces a node's outputs once it's produced them
    assert run.manifest.output.fbp == {}


@pytest.mark.anyio
async def test_a_failure_is_recorded_as_the_runs_failed_step(mocker: MockerFixture, tracked_jobs):
    processor = mocker.patch(
        "wps_sfms.raster_graph.nodes.ignition_probability.IgnitionProbabilityProcessor"
    ).return_value
    processor.process = AsyncMock(side_effect=RuntimeError("ignition probability failed"))
    run = a_run(addresser=an_addresser())

    with pytest.raises(RuntimeError, match="ignition probability failed"):
        await calculate_ignition_probability(run, "fuel.tif", INDEX_KEYS)

    assert tracked_jobs == [SFMSRunLogJobName.IGNITION_PROBABILITY_CALCULATION]
    assert run.manifest.failed_step == SFMSRunLogJobName.IGNITION_PROBABILITY_CALCULATION.value
    assert run.manifest.output.fbp == {}
