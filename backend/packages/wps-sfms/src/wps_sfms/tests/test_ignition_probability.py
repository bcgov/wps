"""Tests for the BC Wildfire Ignition Probability equations and raster publication."""

import math
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import numpy as np
import pytest
from pytest_mock import MockerFixture
from wps_shared.run_type import RunType

from wps_sfms.interpolation.common import SFMS_NO_DATA
from wps_sfms.processors.ignition_probability import (
    IgnitionProbabilityDatasets,
    IgnitionProbabilityProcessor,
    calculate_ignition_probability,
)
from wps_sfms.raster_inputs import IgnitionProbabilityInputs
from wps_sfms.tests.raster_test_utils import TEST_INPUT_NODATA, create_test_wps_dataset


def calculate(
    fuel: np.ndarray,
    ffmc: np.ndarray,
    dmc: np.ndarray,
    dc: np.ndarray,
    isi: np.ndarray,
    bui: np.ndarray,
) -> np.ndarray:
    """Calculate ignition probability from in-memory rasters, NaN written as the raster's nodata."""

    def as_dataset(name: str, values: np.ndarray):
        values = np.asarray(values, dtype=np.float32)
        return create_test_wps_dataset(
            f"{name}.tif", np.where(np.isnan(values), TEST_INPUT_NODATA, values)
        )

    return calculate_ignition_probability(
        IgnitionProbabilityDatasets(
            fuel=as_dataset("fuel", fuel),
            ffmc=as_dataset("ffmc", ffmc),
            dmc=as_dataset("dmc", dmc),
            dc=as_dataset("dc", dc),
            isi=as_dataset("isi", isi),
            bui=as_dataset("bui", bui),
        )
    )


# The expected E of every combustible national fuel grid value, written out from the legacy SFMS
# equation each case is named for
@pytest.mark.parametrize(
    "fuel_values,exponent",
    [
        pytest.param([1], 1.965 - 0.704 * 5.5, id="1B"),
        pytest.param([2, 5, 50, 70, 80], 2.766 - 0.005 * 300.5 - 0.396 * 5.5, id="9BC"),
        pytest.param([3, 4, 6], 2.107 - 0.727 * 5.5, id="BC Dry Pine"),
        pytest.param([7], 1.563 - 0.005 * 60.5 - 0.478 * 5.5, id="4BC"),
        pytest.param([11], 3.503 - 0.044 * 42.5 - 0.407 * 5.5, id="8A"),
        pytest.param([12], 14.0 - 0.121 * 92.5 - 0.010 * 42.5, id="8"),
        pytest.param([40], 25.540 - 0.264 * 92.5 - 0.036 * 42.5, id="7A"),
        pytest.param([21, 22, 23], 7.219 - 0.107 * 92.5, id="2A"),
        pytest.param([31, 32], 0.161 - 0.016 * 42.5 - 0.240 * 5.5, id="SaA"),
    ],
)
def test_bc_equations_for_every_temporal_fuel(fuel_values, exponent):
    fuel = np.array([fuel_values], dtype=np.float32)
    # Fractional values, which the legacy raster wrapper would have truncated
    result = calculate(
        fuel,
        ffmc=np.full(fuel.shape, 92.5),
        dmc=np.full(fuel.shape, 42.5),
        dc=np.full(fuel.shape, 300.5),
        isi=np.full(fuel.shape, 5.5),
        bui=np.full(fuel.shape, 60.5),
    )
    # The tolerance allows for E being summed from float32 index rasters
    np.testing.assert_allclose(
        result,
        100 / (1 + math.exp(exponent)),
        rtol=1e-5,
    )


def test_nodata_only_affects_equations_that_need_the_missing_index():
    # C1, C2, D2, S1, non-fuel, water and fuel nodata
    fuel = np.array([[1, 2, 12, 21, 101, 102, np.nan]])
    present = np.full(fuel.shape, 5.5)
    missing = np.full(fuel.shape, np.nan)

    result = calculate(fuel, ffmc=missing, dmc=present, dc=missing, isi=present, bui=present)

    # C1 reads ISI alone
    assert result[0, 0] == pytest.approx(100 / (1 + math.exp(1.965 - 0.704 * 5.5)))
    # C2 reads DC, and D2 and S1 read FFMC; non-fuel and water are zero whatever is missing
    expected = np.array(
        [[SFMS_NO_DATA, SFMS_NO_DATA, SFMS_NO_DATA, 0, 0, SFMS_NO_DATA]], dtype=np.float32
    )
    np.testing.assert_array_equal(result[:, 1:], expected)


def test_fuel_without_an_equation_is_rejected():
    fuel = np.array([[999]])
    index = np.ones((1, 1))
    with pytest.raises(ValueError, match="without an ignition probability equation"):
        calculate(fuel, ffmc=index, dmc=index, dc=index, isi=index, bui=index)


PROCESSOR_INPUTS = IgnitionProbabilityInputs(
    fuel_key="/vsis3/test/fuel.tif",
    ffmc_key="/vsis3/test/ffmc.tif",
    dmc_key="/vsis3/test/dmc.tif",
    dc_key="/vsis3/test/dc.tif",
    isi_key="/vsis3/test/isi.tif",
    bui_key="/vsis3/test/bui.tif",
    output_key="ignition_probability.tif",
    run_type=RunType.ACTUAL,
)


def c2_pixel_context(dc: float = 5.5):
    """Open one C2 pixel's rasters, with every index at 5.5 unless ``dc`` says otherwise."""
    values = {
        PROCESSOR_INPUTS.fuel_key: 2,
        PROCESSOR_INPUTS.ffmc_key: 5.5,
        PROCESSOR_INPUTS.dmc_key: 5.5,
        PROCESSOR_INPUTS.dc_key: dc,
        PROCESSOR_INPUTS.isi_key: 5.5,
        PROCESSOR_INPUTS.bui_key: 5.5,
    }

    @contextmanager
    def dataset_context(keys):
        # Reversed, since the rasters are bound by path rather than by the order they open in
        yield [
            create_test_wps_dataset(key, np.array([[values[key]]], dtype=np.float32))
            for key in reversed(keys)
        ]

    return dataset_context


def capture_published_rasters(mocker: MockerFixture) -> dict:
    """Patch publishing to record the published raster's key, band metadata and value."""
    captured = {}

    async def capture_publish(*, dataset, output_key, **_kwargs):
        band = dataset.as_gdal_ds().GetRasterBand(1)
        captured.update(
            output_key=output_key,
            description=band.GetDescription(),
            unit=band.GetUnitType(),
            nodata=band.GetNoDataValue(),
            value=band.ReadAsArray()[0, 0],
        )
        return SimpleNamespace(output_key=output_key, cog_key=f"{output_key}.cog")

    mocker.patch("wps_shared.utils.s3.gdal.VSICurlClearCache")
    mocker.patch("wps_sfms.raster_output.publish_dataset", side_effect=capture_publish)
    return captured


def existing_rasters(exist: bool = True) -> SimpleNamespace:
    return SimpleNamespace(all_objects_exist=AsyncMock(return_value=exist))


@pytest.mark.anyio
@pytest.mark.usefixtures("output_mask")
async def test_processor_publishes_the_calculated_raster_with_its_metadata(
    mocker: MockerFixture,
):
    captured = capture_published_rasters(mocker)

    await IgnitionProbabilityProcessor().process(
        existing_rasters(), c2_pixel_context(), PROCESSOR_INPUTS
    )

    assert captured == {
        "output_key": "ignition_probability.tif",
        "description": "wildfire_ignition_probability",
        "unit": "%",
        "nodata": pytest.approx(SFMS_NO_DATA),
        "value": pytest.approx(100 / (1 + math.exp(2.766 - 0.005 * 5.5 - 0.396 * 5.5))),
    }


@pytest.mark.anyio
@pytest.mark.usefixtures("output_mask")
async def test_processor_publishes_nodata_where_an_index_raster_has_no_value(
    mocker: MockerFixture,
):
    captured = capture_published_rasters(mocker)

    # C2 reads DC, so a DC pixel at its raster's nodata value leaves no probability
    await IgnitionProbabilityProcessor().process(
        existing_rasters(), c2_pixel_context(dc=TEST_INPUT_NODATA), PROCESSOR_INPUTS
    )

    assert captured["value"] == pytest.approx(SFMS_NO_DATA)


@pytest.mark.anyio
async def test_processor_rejects_mismatched_grid(mocker: MockerFixture):
    mocker.patch("wps_shared.utils.s3.gdal.VSICurlClearCache")
    mocker.patch("wps_sfms.raster_dependencies.rasters_match", return_value=False)
    publish = mocker.patch("wps_sfms.raster_output.publish_dataset", new=AsyncMock())
    processor = IgnitionProbabilityProcessor()
    s3_client = existing_rasters()
    dataset_context = c2_pixel_context()

    with pytest.raises(ValueError, match="does not match the fuel grid"):
        await processor.process(s3_client, dataset_context, PROCESSOR_INPUTS)

    publish.assert_not_awaited()


@pytest.mark.anyio
async def test_processor_rejects_missing_dependency(mocker: MockerFixture):
    mocker.patch("wps_shared.utils.s3.gdal.VSICurlClearCache")
    processor = IgnitionProbabilityProcessor()
    s3_client = existing_rasters(exist=False)
    dataset_context = c2_pixel_context()

    with pytest.raises(RuntimeError, match="Missing raster dependencies"):
        await processor.process(s3_client, dataset_context, PROCESSOR_INPUTS)

    s3_client.all_objects_exist.assert_awaited_once_with(
        PROCESSOR_INPUTS.fuel_key,
        PROCESSOR_INPUTS.ffmc_key,
        PROCESSOR_INPUTS.dmc_key,
        PROCESSOR_INPUTS.dc_key,
        PROCESSOR_INPUTS.isi_key,
        PROCESSOR_INPUTS.bui_key,
    )
