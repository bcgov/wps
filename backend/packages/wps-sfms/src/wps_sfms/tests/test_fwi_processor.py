from contextlib import contextmanager
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import numpy as np
import pytest
from pytest_mock import MockerFixture
from wps_shared.geospatial.wps_dataset import WPSDataset
from wps_shared.run_type import RunType
from wps_shared.sfms.raster_addresser import FWIParameter, SFMSInterpolatedWeatherParameter
from wps_shared.tests.geospatial.dataset_common import (
    create_mock_input_dataset_context,
    create_mock_wps_dataset,
)
from wps_shared.utils.s3_client import S3Client

from wps_sfms.interpolation.common import SFMS_NO_DATA
from wps_sfms.processors.fwi import FWIProcessor
from wps_sfms.processors.fwi_calculators import (
    BUICalculator,
    DCCalculator,
    DMCCalculator,
    FFMCCalculator,
    FWIFinalCalculator,
    ISICalculator,
)
from wps_sfms.raster_inputs import FWIInputs

TEST_DATETIME = datetime(2024, 10, 10, 20, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def output_mask(mocker: MockerFixture):
    mask = create_mock_wps_dataset()

    @contextmanager
    def mask_context():
        yield mask

    mocker.patch("wps_sfms.processors.fwi.open_bc_mask_dataset", side_effect=mask_context)
    yield mask
    mask.close()


def make_fwi_inputs(fwi_param: FWIParameter, run_type: RunType = RunType.ACTUAL) -> FWIInputs:
    param = fwi_param.value
    date_str = "20241010"
    date_iso = "2024-10-10"
    prev_date_str = "20241009"
    prev_date_iso = "2024-10-09"
    s3_prefix = "/vsis3/test-bucket"
    output_key = f"sfms/calculated/{run_type.value}/{date_iso}/{param}{date_str}.tif"

    weather_keys = {
        SFMSInterpolatedWeatherParameter.TEMP: f"{s3_prefix}/sfms/interpolated/temp/2024/10/10/temp_{date_str}.tif",
        SFMSInterpolatedWeatherParameter.RH: f"{s3_prefix}/sfms/interpolated/rh/2024/10/10/rh_{date_str}.tif",
        SFMSInterpolatedWeatherParameter.PRECIP: f"{s3_prefix}/sfms/interpolated/precip/2024/10/10/precip_{date_str}.tif",
        SFMSInterpolatedWeatherParameter.WIND_SPEED: f"{s3_prefix}/sfms/interpolated/wind_speed/2024/10/10/wind_speed_{date_str}.tif",
    }

    if fwi_param in (FWIParameter.FFMC, FWIParameter.DMC, FWIParameter.DC):
        index_keys = {
            fwi_param: f"{s3_prefix}/sfms/uploads/actual/{prev_date_iso}/{param}{prev_date_str}.tif"
        }
    elif fwi_param == FWIParameter.ISI:
        index_keys = {
            FWIParameter.FFMC: f"{s3_prefix}/sfms/calculated/actual/{date_iso}/ffmc{date_str}.tif"
        }
    elif fwi_param == FWIParameter.BUI:
        index_keys = {
            FWIParameter.DMC: f"{s3_prefix}/sfms/calculated/actual/{date_iso}/dmc{date_str}.tif",
            FWIParameter.DC: f"{s3_prefix}/sfms/calculated/actual/{date_iso}/dc{date_str}.tif",
        }
    elif fwi_param == FWIParameter.FWI:
        index_keys = {
            FWIParameter.ISI: f"{s3_prefix}/sfms/calculated/actual/{date_iso}/isi{date_str}.tif",
            FWIParameter.BUI: f"{s3_prefix}/sfms/calculated/actual/{date_iso}/bui{date_str}.tif",
        }
    else:
        raise AssertionError(f"Unhandled FWI parameter for test: {fwi_param}")

    return FWIInputs(
        weather_keys=weather_keys,
        index_keys=index_keys,
        output_key=output_key,
        run_type=run_type,
    )


@pytest.mark.anyio
async def test_fwi_processor_ffmc(mocker: MockerFixture):
    """Test that calculate_index with FFMCCalculator loads correct inputs and produces output."""
    processor = FWIProcessor(TEST_DATETIME)
    fwi_inputs = make_fwi_inputs(FWIParameter.FFMC)

    _, mock_input_dataset_context = create_mock_input_dataset_context(5)

    publish_spy = mocker.patch(
        "wps_sfms.processors.fwi.publish_dataset",
        new=AsyncMock(),
    )
    rasters_match_spy = mocker.patch(
        "wps_sfms.raster_dependencies.rasters_match", return_value=True
    )
    clear_cache = mocker.patch("wps_shared.utils.s3.gdal.VSICurlClearCache")

    async with S3Client() as mock_s3_client:
        mock_all_objects_exist = AsyncMock(return_value=True)
        mocker.patch.object(mock_s3_client, "all_objects_exist", new=mock_all_objects_exist)

        await processor.calculate_index(
            mock_s3_client, mock_input_dataset_context, FFMCCalculator(), fwi_inputs
        )

        # Verify every input key was checked in one call
        assert mock_all_objects_exist.call_count == 1

        # Verify all required weather rasters were checked against the FWI grid
        assert rasters_match_spy.call_count == 4

        assert publish_spy.call_count == 1
        assert publish_spy.await_args.kwargs["output_key"] == fwi_inputs.output_key
        clear_cache.assert_called_once_with()


@pytest.mark.anyio
async def test_fwi_processor_masks_calculated_value_and_sets_nodata_metadata(
    mocker: MockerFixture,
    output_mask: WPSDataset,
):
    """Test that the calculation produced a number (42), the BC mask excluded that pixel, and the published value became nodata."""
    processor = FWIProcessor(TEST_DATETIME)
    fwi_inputs = make_fwi_inputs(FWIParameter.FFMC)
    _, mock_input_dataset_context = create_mock_input_dataset_context(5)
    calculator = FFMCCalculator()
    mocker.patch.object(
        calculator,
        "calculate",
        return_value=np.array([[42.0]], dtype=np.float32),
    )
    output_mask.as_gdal_ds().GetRasterBand(1).WriteArray(np.array([[0]], dtype=np.float32))
    captured_nodata = None
    captured_value = None

    async def capture_publish_dataset(*, dataset, output_key, **_kwargs):
        nonlocal captured_nodata, captured_value
        output_band = dataset.as_gdal_ds().GetRasterBand(1)
        captured_nodata = output_band.GetNoDataValue()
        captured_value = output_band.ReadAsArray()[0, 0]
        return SimpleNamespace(output_key=output_key, cog_key=None)

    mocker.patch("wps_sfms.raster_dependencies.rasters_match", return_value=True)
    mocker.patch("wps_sfms.processors.fwi.publish_dataset", side_effect=capture_publish_dataset)

    async with S3Client() as mock_s3_client:
        mocker.patch.object(mock_s3_client, "all_objects_exist", new=AsyncMock(return_value=True))

        await processor.calculate_index(
            mock_s3_client, mock_input_dataset_context, calculator, fwi_inputs
        )

    assert captured_nodata == pytest.approx(SFMS_NO_DATA)
    assert captured_value == pytest.approx(SFMS_NO_DATA)


@pytest.mark.anyio
async def test_fwi_processor_dmc(mocker: MockerFixture):
    """Test that calculate_index with DMCCalculator produces output with correct key."""
    processor = FWIProcessor(TEST_DATETIME)
    fwi_inputs = make_fwi_inputs(FWIParameter.DMC)

    _, mock_input_dataset_context = create_mock_input_dataset_context(4)

    publish_spy = mocker.patch(
        "wps_sfms.processors.fwi.publish_dataset",
        new=AsyncMock(),
    )

    async with S3Client() as mock_s3_client:
        mocker.patch.object(mock_s3_client, "all_objects_exist", new=AsyncMock(return_value=True))

        await processor.calculate_index(
            mock_s3_client,
            mock_input_dataset_context,
            DMCCalculator(),
            fwi_inputs,
        )

        assert publish_spy.call_count == 1
        assert publish_spy.await_args.kwargs["output_key"] == fwi_inputs.output_key


@pytest.mark.anyio
async def test_fwi_processor_dc(mocker: MockerFixture):
    """Test that calculate_index with DCCalculator produces output with correct key."""
    processor = FWIProcessor(TEST_DATETIME)
    fwi_inputs = make_fwi_inputs(FWIParameter.DC)

    _, mock_input_dataset_context = create_mock_input_dataset_context(4)

    publish_spy = mocker.patch(
        "wps_sfms.processors.fwi.publish_dataset",
        new=AsyncMock(),
    )

    async with S3Client() as mock_s3_client:
        mocker.patch.object(mock_s3_client, "all_objects_exist", new=AsyncMock(return_value=True))

        await processor.calculate_index(
            mock_s3_client,
            mock_input_dataset_context,
            DCCalculator(),
            fwi_inputs,
        )

        assert publish_spy.call_count == 1
        assert publish_spy.await_args.kwargs["output_key"] == fwi_inputs.output_key


@pytest.mark.anyio
@pytest.mark.parametrize(
    "calculator,fwi_param",
    [(FFMCCalculator(), FWIParameter.FFMC), (DMCCalculator(), FWIParameter.DMC)],
    ids=["ffmc", "dmc"],
)
async def test_fwi_processor_missing_input_rasters(mocker: MockerFixture, calculator, fwi_param):
    """Test that processor bails when any input raster doesn't exist."""
    processor = FWIProcessor(TEST_DATETIME)
    fwi_inputs = make_fwi_inputs(fwi_param)

    _, mock_input_dataset_context = create_mock_input_dataset_context(len(calculator.all_inputs))

    async with S3Client() as mock_s3_client:
        mocker.patch.object(mock_s3_client, "all_objects_exist", new=AsyncMock(return_value=False))
        publish_spy = mocker.patch(
            "wps_sfms.processors.fwi.publish_dataset",
            new=AsyncMock(),
        )

        with pytest.raises(RuntimeError, match="Missing raster dependencies"):
            await processor.calculate_index(
                mock_s3_client, mock_input_dataset_context, calculator, fwi_inputs
            )

        publish_spy.assert_not_called()


@pytest.mark.anyio
async def test_fwi_processor_inputs_without_a_required_raster(mocker: MockerFixture):
    """Test that processor bails when the inputs don't name a raster the calculator reads."""
    processor = FWIProcessor(TEST_DATETIME)
    fwi_inputs = make_fwi_inputs(FWIParameter.ISI)
    del fwi_inputs.weather_keys[SFMSInterpolatedWeatherParameter.WIND_SPEED]

    _, mock_input_dataset_context = create_mock_input_dataset_context(2)

    async with S3Client() as mock_s3_client:
        exists_spy = mocker.patch.object(
            mock_s3_client, "all_objects_exist", new=AsyncMock(return_value=True)
        )

        with pytest.raises(ValueError, match="No input raster given for isi: wind_speed"):
            await processor.calculate_index(
                mock_s3_client, mock_input_dataset_context, ISICalculator(), fwi_inputs
            )

        exists_spy.assert_not_called()


@pytest.mark.anyio
@pytest.mark.parametrize(
    "match_side_effects,expected_message",
    [
        ([False], "temperature raster does not match the fuel grid"),
        ([True, False], "relative_humidity raster does not match the fuel grid"),
        ([True, True, False], "wind_speed raster does not match the fuel grid"),
        ([True, True, True, False], "precipitation raster does not match the fuel grid"),
    ],
    ids=["temp_mismatch", "rh_mismatch", "wind_mismatch", "precip_mismatch"],
)
async def test_fwi_processor_raster_mismatch_raises(
    mocker: MockerFixture, match_side_effects, expected_message
):
    """Test that ValueError is raised when any weather raster does not match the FWI grid."""
    processor = FWIProcessor(TEST_DATETIME)
    fwi_inputs = make_fwi_inputs(FWIParameter.FFMC)

    _, mock_input_dataset_context = create_mock_input_dataset_context(5)
    mocker.patch("wps_sfms.raster_dependencies.rasters_match", side_effect=match_side_effects)

    async with S3Client() as mock_s3_client:
        mocker.patch.object(mock_s3_client, "all_objects_exist", new=AsyncMock(return_value=True))
        publish_spy = mocker.patch(
            "wps_sfms.processors.fwi.publish_dataset",
            new=AsyncMock(),
        )

        with pytest.raises(ValueError, match=expected_message):
            await processor.calculate_index(
                mock_s3_client, mock_input_dataset_context, FFMCCalculator(), fwi_inputs
            )

        publish_spy.assert_not_called()


@pytest.mark.anyio
async def test_fwi_processor_run_type_in_output_key(mocker: MockerFixture):
    """Test that the run_type from FWIInputs ends up in the output key."""
    processor = FWIProcessor(TEST_DATETIME)
    actual_inputs = make_fwi_inputs(FWIParameter.FFMC, run_type=RunType.ACTUAL)
    forecast_inputs = make_fwi_inputs(FWIParameter.FFMC, run_type=RunType.FORECAST)

    assert "actual" in actual_inputs.output_key
    assert "forecast" not in actual_inputs.output_key

    assert "forecast" in forecast_inputs.output_key
    assert "actual" not in forecast_inputs.output_key

    _, mock_input_dataset_context = create_mock_input_dataset_context(5)
    publish_spy = mocker.patch(
        "wps_sfms.processors.fwi.publish_dataset",
        new=AsyncMock(),
    )

    async with S3Client() as mock_s3_client:
        mocker.patch.object(mock_s3_client, "all_objects_exist", new=AsyncMock(return_value=True))

        await processor.calculate_index(
            mock_s3_client, mock_input_dataset_context, FFMCCalculator(), actual_inputs
        )

        output_key = publish_spy.await_args.kwargs["output_key"]
        assert "actual" in output_key
        assert "forecast" not in output_key


@pytest.mark.anyio
async def test_fwi_processor_isi(mocker: MockerFixture):
    """Test that calculate_index with ISICalculator produces output with correct key."""
    processor = FWIProcessor(TEST_DATETIME)
    fwi_inputs = make_fwi_inputs(FWIParameter.ISI)

    _, mock_input_dataset_context = create_mock_input_dataset_context(2)

    publish_spy = mocker.patch(
        "wps_sfms.processors.fwi.publish_dataset",
        new=AsyncMock(),
    )
    rasters_match_spy = mocker.patch(
        "wps_sfms.raster_dependencies.rasters_match", return_value=True
    )

    async with S3Client() as mock_s3_client:
        mocker.patch.object(mock_s3_client, "all_objects_exist", new=AsyncMock(return_value=True))

        await processor.calculate_index(
            mock_s3_client,
            mock_input_dataset_context,
            ISICalculator(),
            fwi_inputs,
        )

        assert rasters_match_spy.call_count == 1
        assert publish_spy.call_count == 1
        assert publish_spy.await_args.kwargs["output_key"] == fwi_inputs.output_key


@pytest.mark.anyio
async def test_fwi_processor_bui(mocker: MockerFixture):
    """Test that calculate_index with BUICalculator produces output with correct key."""
    processor = FWIProcessor(TEST_DATETIME)
    fwi_inputs = make_fwi_inputs(FWIParameter.BUI)

    _, mock_input_dataset_context = create_mock_input_dataset_context(2)

    publish_spy = mocker.patch(
        "wps_sfms.processors.fwi.publish_dataset",
        new=AsyncMock(),
    )
    rasters_match_spy = mocker.patch(
        "wps_sfms.raster_dependencies.rasters_match", return_value=True
    )

    async with S3Client() as mock_s3_client:
        mocker.patch.object(mock_s3_client, "all_objects_exist", new=AsyncMock(return_value=True))

        await processor.calculate_index(
            mock_s3_client,
            mock_input_dataset_context,
            BUICalculator(),
            fwi_inputs,
        )

        assert rasters_match_spy.call_count == 1
        assert publish_spy.call_count == 1
        assert publish_spy.await_args.kwargs["output_key"] == fwi_inputs.output_key


@pytest.mark.anyio
async def test_fwi_processor_fwi(mocker: MockerFixture):
    """Test that calculate_index with FWIFinalCalculator produces output with correct key."""
    processor = FWIProcessor(TEST_DATETIME)
    fwi_inputs = make_fwi_inputs(FWIParameter.FWI)

    _, mock_input_dataset_context = create_mock_input_dataset_context(2)

    publish_spy = mocker.patch(
        "wps_sfms.processors.fwi.publish_dataset",
        new=AsyncMock(),
    )
    rasters_match_spy = mocker.patch(
        "wps_sfms.raster_dependencies.rasters_match", return_value=True
    )

    async with S3Client() as mock_s3_client:
        mocker.patch.object(mock_s3_client, "all_objects_exist", new=AsyncMock(return_value=True))

        await processor.calculate_index(
            mock_s3_client,
            mock_input_dataset_context,
            FWIFinalCalculator(),
            fwi_inputs,
        )

        assert rasters_match_spy.call_count == 1
        assert publish_spy.call_count == 1
        assert publish_spy.await_args.kwargs["output_key"] == fwi_inputs.output_key


@pytest.mark.anyio
async def test_fwi_processor_cog_failure_propagates(mocker: MockerFixture):
    """If COG generation fails after a successful persist, the error propagates.

    This covers the partial-success scenario where the raster is written to S3
    but the COG is not — the caller must see the failure so it can be retried.
    """
    processor = FWIProcessor(TEST_DATETIME)
    fwi_inputs = make_fwi_inputs(FWIParameter.FFMC)

    _, mock_input_dataset_context = create_mock_input_dataset_context(5)
    mocker.patch("wps_sfms.raster_dependencies.rasters_match", return_value=True)
    publish_spy = mocker.patch(
        "wps_sfms.processors.fwi.publish_dataset",
        side_effect=RuntimeError("COG generation failed"),
    )
    clear_cache = mocker.patch("wps_shared.utils.s3.gdal.VSICurlClearCache")

    async with S3Client() as mock_s3_client:
        mocker.patch.object(mock_s3_client, "all_objects_exist", new=AsyncMock(return_value=True))

        with pytest.raises(RuntimeError, match="COG generation failed"):
            await processor.calculate_index(
                mock_s3_client, mock_input_dataset_context, FFMCCalculator(), fwi_inputs
            )

        publish_spy.assert_called_once()
        clear_cache.assert_called_once_with()
