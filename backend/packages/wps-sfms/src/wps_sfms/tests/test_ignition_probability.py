"""Tests for the BC Wildfire Ignition Probability equations and raster publication."""

import math
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import numpy as np
import pytest
from pytest_mock import MockerFixture
from wps_shared.run_type import RunType
from wps_shared.sfms.raster_addresser import FWIParameter

from wps_sfms.interpolation.common import SFMS_NO_DATA
from wps_sfms.processors.ignition_probability import (
    IGNITION_PROBABILITY_INDEX_PARAMETERS,
    IgnitionProbabilityProcessor,
    calculate_ignition_probability_values,
)
from wps_sfms.raster_inputs import IgnitionProbabilityInputs
from wps_sfms.tests.raster_test_utils import TEST_INPUT_NODATA, create_test_wps_dataset


def as_dataset(name: str, values: np.ndarray):
    """An in-memory raster of ``values``, with NaN written as the raster's nodata."""
    values = np.asarray(values, dtype=np.float32)
    return create_test_wps_dataset(
        f"{name}.tif", np.where(np.isnan(values), TEST_INPUT_NODATA, values)
    )


def calculate(fuel: np.ndarray, indices: dict[FWIParameter, np.ndarray]) -> np.ndarray:
    """Calculate ignition probability from arrays, as rasters."""
    return calculate_ignition_probability_values(
        as_dataset("fuel", fuel),
        {parameter: as_dataset(parameter.value, array) for parameter, array in indices.items()},
    )


# The expected E of every combustible national fuel grid value, written out from the legacy SFMS
# equation each case is named for
@pytest.mark.parametrize(
    "fuel_values,expression",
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
def test_bc_equations_for_every_temporal_fuel(fuel_values, expression):
    fuel = np.array([fuel_values], dtype=np.float32)
    # Fractional values, which the legacy raster wrapper would have truncated
    indices = {
        parameter: np.full(fuel.shape, value, dtype=np.float32)
        for parameter, value in (
            (FWIParameter.FFMC, 92.5),
            (FWIParameter.DMC, 42.5),
            (FWIParameter.DC, 300.5),
            (FWIParameter.ISI, 5.5),
            (FWIParameter.BUI, 60.5),
        )
    }
    # The tolerance allows for E being summed from float32 index rasters
    np.testing.assert_allclose(
        calculate(fuel, indices),
        100 / (1 + math.exp(expression)),
        rtol=1e-5,
    )


def test_nodata_only_affects_equations_that_need_the_missing_index():
    # C1, C2, D2, S1, non-fuel, water and fuel nodata
    fuel = np.array([[1, 2, 12, 21, 101, 102, np.nan]])
    indices = {parameter: np.full(fuel.shape, 5.5) for parameter in FWIParameter}
    indices[FWIParameter.DC][:] = np.nan
    indices[FWIParameter.FFMC][:] = np.nan

    result = calculate(fuel, indices)

    # C1 reads ISI alone
    assert result[0, 0] == pytest.approx(100 / (1 + math.exp(1.965 - 0.704 * 5.5)))
    # C2 reads DC, and D2 and S1 read FFMC; non-fuel and water are zero whatever is missing
    expected = np.array(
        [[SFMS_NO_DATA, SFMS_NO_DATA, SFMS_NO_DATA, 0, 0, SFMS_NO_DATA]], dtype=np.float32
    )
    np.testing.assert_array_equal(result[:, 1:], expected)


def test_fuel_without_an_equation_is_rejected():
    fuel = as_dataset("fuel", np.array([[999]]))
    indices = {
        parameter: as_dataset(parameter.value, np.ones((1, 1))) for parameter in FWIParameter
    }
    with pytest.raises(ValueError, match="without an ignition probability equation"):
        calculate_ignition_probability_values(fuel, indices)


@pytest.mark.anyio
@pytest.mark.usefixtures("output_mask")
async def test_processor_publishes_the_calculated_raster_with_its_metadata(
    mocker: MockerFixture,
):
    fuel_key = "/vsis3/test/fuel.tif"
    # every index the run has, FWI included, of which the equations read all but FWI
    index_keys = {parameter: f"/vsis3/test/{parameter.value}.tif" for parameter in FWIParameter}
    # One C2 pixel with every index it reads at 5.5. FWI has no raster, so opening it would fail.
    values = {fuel_key: np.array([[2]], dtype=np.float32)}
    values.update(
        {
            index_keys[parameter]: np.array([[5.5]], dtype=np.float32)
            for parameter in IGNITION_PROBABILITY_INDEX_PARAMETERS
        }
    )
    captured = {}

    @contextmanager
    def dataset_context(keys):
        # Reversed, since the rasters are bound by path rather than by the order they open in
        yield [create_test_wps_dataset(key, values[key]) for key in reversed(keys)]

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
    s3_client = SimpleNamespace(all_objects_exist=AsyncMock(return_value=True))

    inputs = IgnitionProbabilityInputs(
        fuel_key=fuel_key,
        index_keys=index_keys,
        output_key="ignition_probability.tif",
        run_type=RunType.ACTUAL,
    )

    await IgnitionProbabilityProcessor().process(s3_client, dataset_context, inputs)

    assert captured == {
        "output_key": "ignition_probability.tif",
        "description": "wildfire_ignition_probability",
        "unit": "%",
        "nodata": pytest.approx(SFMS_NO_DATA),
        "value": pytest.approx(100 / (1 + math.exp(2.766 - 0.005 * 5.5 - 0.396 * 5.5))),
    }
