"""Tests for the foliar moisture content node."""

from datetime import date
from unittest.mock import AsyncMock

import pytest
from pytest_mock import MockerFixture
from wps_shared.db.models.sfms_run import SFMSRunLogJobName

from wps_sfms.processors.foliar_moisture_content import FoliarMoistureContentKeys
from wps_sfms.raster_graph.node import Produced
from wps_sfms.raster_graph.nodes.fmc import calculate_fmc
from wps_sfms.rasters import DerivedRaster
from wps_sfms.tests.run_test_utils import (
    a_run,
)

FMC_KEY = "sfms_ng/fmc/fmc_20250704.tif"

# manifest keys strip this bucket's GDAL prefix
pytestmark = pytest.mark.usefixtures("some_bucket")


@pytest.mark.anyio
async def test_calculating_fmc_records_its_failure(mocker: MockerFixture, tracked_jobs):
    processor = mocker.patch(
        "wps_sfms.raster_graph.nodes.fmc.FoliarMoistureContentProcessor"
    ).return_value
    processor.process = AsyncMock(side_effect=RuntimeError("fmc failed"))
    run = a_run()

    with pytest.raises(RuntimeError, match="fmc failed"):
        await calculate_fmc(run, FMC_KEY)

    assert run.manifest.failed_step == SFMSRunLogJobName.FOLIAR_MOISTURE_CONTENT.value
    # nothing is recorded until it's known whether it calculated or reused FMC
    assert run.manifest.input.fmc_raster is None
    assert run.manifest.output.fmc_raster is None
    assert run.manifest.reused.fmc_raster is None


@pytest.mark.anyio
async def test_fmc_is_calculated_from_its_static_inputs(mocker: MockerFixture, tracked_jobs):
    processor = mocker.patch(
        "wps_sfms.raster_graph.nodes.fmc.FoliarMoistureContentProcessor"
    ).return_value
    processor.process = AsyncMock(
        return_value=FoliarMoistureContentKeys(
            processed_keys={date(2025, 7, 4): FMC_KEY}, reused_keys={}
        )
    )
    run = a_run()

    fmc = await calculate_fmc(run, FMC_KEY)

    assert fmc == Produced(written={DerivedRaster.FMC: FMC_KEY})
    fmc_inputs = processor.process.await_args.args[2]
    assert fmc_inputs.fuel_key == run.base_fuel_raster_path
    assert fmc_inputs.output_keys == {date(2025, 7, 4): FMC_KEY}


@pytest.mark.anyio
async def test_fmc_reuses_an_existing_raster(mocker: MockerFixture, tracked_jobs):
    processor = mocker.patch(
        "wps_sfms.raster_graph.nodes.fmc.FoliarMoistureContentProcessor"
    ).return_value
    # the raster already existed, so nothing was calculated
    processor.process = AsyncMock(
        return_value=FoliarMoistureContentKeys(
            processed_keys={}, reused_keys={date(2025, 7, 4): FMC_KEY}
        )
    )
    run = a_run()

    fmc = await calculate_fmc(run, FMC_KEY)

    assert fmc == Produced(reused={DerivedRaster.FMC: FMC_KEY})
