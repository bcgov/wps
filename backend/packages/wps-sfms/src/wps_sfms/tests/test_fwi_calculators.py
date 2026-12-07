"""Tests for the FWI index calculators."""

from datetime import datetime, timezone

import numpy as np
import pytest
from cffdrs import (
    buildup_index,
    drought_code,
    duff_moisture_code,
    fine_fuel_moisture_code,
    fire_weather_index,
    initial_spread_index,
)
from cffdrs.hourly_fine_fuel_moisture_code import hourly_fine_fuel_moisture_code

from wps_sfms.interpolation.common import SFMS_NO_DATA
from wps_sfms.processors.fwi_calculators import (
    BUI,
    DC,
    DMC,
    FFMC,
    ISI,
    PRECIP,
    RH,
    TEMP,
    WIND_SPEED,
    BUICalculator,
    DCCalculator,
    DMCCalculator,
    FFMCCalculator,
    FWICalculator,
    FWIFinalCalculator,
    HourlyFFMCCalculator,
    ISICalculator,
    ValidPixels,
)
from wps_sfms.tests.raster_test_utils import TEST_INPUT_NODATA, create_test_wps_dataset

WHEN = datetime(2026, 7, 15, 20, tzinfo=timezone.utc)

ALL_CALCULATORS = [
    FFMCCalculator(),
    HourlyFFMCCalculator(),
    DMCCalculator(),
    DCCalculator(),
    ISICalculator(),
    BUICalculator(),
    FWIFinalCalculator(),
]

# realistic value ranges, so every input gets distinct values and a swapped argument shows
VALUE_RANGES = {
    FFMC: (30, 99),
    DMC: (0, 150),
    DC: (0, 600),
    ISI: (0, 30),
    BUI: (0, 200),
    TEMP: (-5, 35),
    RH: (10, 100),
    WIND_SPEED: (0, 40),
    PRECIP: (0, 5),
}


def calculator_id(calculator: FWICalculator) -> str:
    return type(calculator).__name__


def random_values(param, shape=(4, 5), seed=0) -> np.ndarray:
    low, high = VALUE_RANGES[param]
    rng = np.random.default_rng([seed, list(VALUE_RANGES).index(param)])
    return rng.uniform(low, high, shape).astype(np.float32)


def uniform_datasets(calculator: FWICalculator, **overrides):
    """2x2 datasets of a calculator's inputs, each filled with one value; override by param name."""
    fills = {
        FFMC: 85.0,
        DMC: 20.0,
        DC: 200.0,
        ISI: 5.0,
        BUI: 40.0,
        TEMP: 20.0,
        RH: 40.0,
        WIND_SPEED: 10.0,
        PRECIP: 0.0,
    }
    fills.update({param: overrides[param.name] for param in fills if param.name in overrides})
    return {
        param: create_test_wps_dataset(param.value, np.full((2, 2), fills[param], dtype=np.float32))
        for param in calculator.all_inputs
    }


# each calculator, and the scalar cffdrs call it must agree with, with every argument named
ORACLES = [
    (
        FFMCCalculator(),
        lambda v, i: fine_fuel_moisture_code(
            v[FFMC][i], v[TEMP][i], v[RH][i], v[WIND_SPEED][i], v[PRECIP][i]
        ),
    ),
    (
        HourlyFFMCCalculator(),
        lambda v, i: hourly_fine_fuel_moisture_code(
            v[TEMP][i], v[RH][i], v[WIND_SPEED][i], v[PRECIP][i], v[FFMC][i], 1.0
        ),
    ),
    (
        DMCCalculator(),
        lambda v, i: duff_moisture_code(
            v[DMC][i], v[TEMP][i], v[RH][i], v[PRECIP][i], v["latitude"][i], WHEN.month, True
        ),
    ),
    (
        DCCalculator(),
        lambda v, i: drought_code(
            v[DC][i], v[TEMP][i], v[RH][i], v[PRECIP][i], v["latitude"][i], WHEN.month, True
        ),
    ),
    (ISICalculator(), lambda v, i: initial_spread_index(v[FFMC][i], v[WIND_SPEED][i], False)),
    (BUICalculator(), lambda v, i: buildup_index(v[DMC][i], v[DC][i])),
    (FWIFinalCalculator(), lambda v, i: fire_weather_index(v[ISI][i], v[BUI][i])),
]


@pytest.mark.parametrize("calculator,oracle", ORACLES, ids=[calculator_id(c) for c, _ in ORACLES])
def test_matches_cffdrs_at_every_pixel(calculator: FWICalculator, oracle):
    values = {param: random_values(param) for param in calculator.all_inputs}
    datasets = {
        param: create_test_wps_dataset(param.value, array) for param, array in values.items()
    }
    values["latitude"] = datasets[calculator.all_inputs[0]].generate_latitude_array()

    output = calculator.calculate(datasets, WHEN)

    for pixel in np.ndindex(output.shape):
        scalar_values = {key: array.astype(float) for key, array in values.items()}
        assert output[pixel] == pytest.approx(oracle(scalar_values, pixel), rel=1e-4, abs=1e-3)


NODATA_CASES = [
    (calculator, param) for calculator in ALL_CALCULATORS for param in calculator.all_inputs
]


@pytest.mark.parametrize(
    "calculator,missing",
    NODATA_CASES,
    ids=[f"{calculator_id(c)}-{param.value}" for c, param in NODATA_CASES],
)
def test_nodata_in_any_input_is_nodata_in_output(calculator: FWICalculator, missing):
    datasets = uniform_datasets(calculator)
    array = datasets[missing].ds.GetRasterBand(1).ReadAsArray()
    array[0, 0] = TEST_INPUT_NODATA
    datasets[missing] = create_test_wps_dataset(missing.value, array)

    output = calculator.calculate(datasets, WHEN)

    assert output[0, 0] == SFMS_NO_DATA
    assert (output[[0, 1, 1], [1, 0, 1]] != SFMS_NO_DATA).all()


def test_nan_nodata_input_is_nodata_in_output():
    calculator = ISICalculator()
    datasets = uniform_datasets(calculator)
    ffmc = np.full((2, 2), 85.0, dtype=np.float32)
    ffmc[0, 0] = np.nan
    datasets[FFMC] = create_test_wps_dataset(FFMC.value, ffmc, nodata=np.nan)

    output = calculator.calculate(datasets, WHEN)

    assert output[0, 0] == SFMS_NO_DATA
    assert not np.isnan(output).any()


@pytest.mark.parametrize("calculator", ALL_CALCULATORS, ids=calculator_id)
def test_output_is_on_the_first_inputs_grid(calculator: FWICalculator):
    datasets = uniform_datasets(calculator)

    output = calculator.calculate(datasets, WHEN)

    assert output.shape == datasets[calculator.all_inputs[0]].as_gdal_ds().ReadAsArray().shape
    assert output.dtype == np.float32


def test_hourly_ffmc_depends_on_previous_ffmc():
    calculator = HourlyFFMCCalculator()

    from_dry = calculator.calculate(uniform_datasets(calculator, FFMC=90.0), WHEN)
    from_wet = calculator.calculate(uniform_datasets(calculator, FFMC=50.0), WHEN)

    assert (from_dry > from_wet).all()


def test_hourly_ffmc_is_lowered_by_rain():
    calculator = HourlyFFMCCalculator()

    dry = calculator.calculate(uniform_datasets(calculator, PRECIP=0.0), WHEN)
    rainy = calculator.calculate(uniform_datasets(calculator, PRECIP=10.0), WHEN)

    assert (rainy < dry).all()


def test_hourly_ffmc_is_capped_at_the_top_of_the_scale():
    calculator = HourlyFFMCCalculator()
    # uncapped, cffdrs' hourly FFMC gives about 101.6 for these: a faulty station's readings
    datasets = uniform_datasets(calculator, TEMP=101.0, RH=1.0, WIND_SPEED=95.0)

    output = calculator.calculate(datasets, WHEN)

    np.testing.assert_array_equal(output, 101.0)


@pytest.mark.parametrize("calculator", [DMCCalculator(), DCCalculator()], ids=calculator_id)
def test_drought_codes_use_the_month_being_calculated(calculator: FWICalculator):
    datasets = uniform_datasets(calculator)

    january = calculator.calculate(datasets, WHEN.replace(month=1))
    july = calculator.calculate(datasets, WHEN.replace(month=7))

    assert (july > january).all()


@pytest.mark.parametrize(
    "calculator,index_params,weather_params",
    [
        (FFMCCalculator(), (FFMC,), (TEMP, RH, WIND_SPEED, PRECIP)),
        (HourlyFFMCCalculator(), (FFMC,), (TEMP, RH, WIND_SPEED, PRECIP)),
        (DMCCalculator(), (DMC,), (TEMP, RH, PRECIP)),
        (DCCalculator(), (DC,), (TEMP, RH, PRECIP)),
        (ISICalculator(), (FFMC,), (WIND_SPEED,)),
        (BUICalculator(), (DMC, DC), ()),
        (FWIFinalCalculator(), (ISI, BUI), ()),
    ],
    ids=lambda x: calculator_id(x) if isinstance(x, FWICalculator) else "",
)
def test_required_params_split_inputs_by_kind(calculator, index_params, weather_params):
    assert calculator.required_index_params == index_params
    assert calculator.required_weather_params == weather_params


@pytest.mark.parametrize(
    "calculator,previous_step_inputs",
    [
        (FFMCCalculator(), (FFMC,)),
        (HourlyFFMCCalculator(), (FFMC,)),
        (DMCCalculator(), (DMC,)),
        (DCCalculator(), (DC,)),
        (ISICalculator(), ()),
        (BUICalculator(), ()),
        (FWIFinalCalculator(), ()),
    ],
    ids=lambda x: calculator_id(x) if isinstance(x, FWICalculator) else "",
)
def test_only_the_moisture_codes_read_their_previous_value(calculator, previous_step_inputs):
    assert calculator.previous_step_inputs == previous_step_inputs


class TestValidPixels:
    @staticmethod
    def pixels(**arrays) -> ValidPixels:
        datasets = {
            param: create_test_wps_dataset(
                param.value, np.array(arrays[param.name], dtype=np.float32)
            )
            for param in (FFMC, WIND_SPEED)
            if param.name in arrays
        }
        return ValidPixels(datasets, reference=next(iter(datasets.values())), when=WHEN)

    def test_a_pixel_missing_in_any_input_is_invalid(self):
        nodata = TEST_INPUT_NODATA
        pixels = self.pixels(FFMC=[[nodata, 80], [80, 80]], WIND_SPEED=[[10, 10], [nodata, 10]])

        assert pixels.mask.tolist() == [[False, True], [False, True]]

    def test_values_are_the_valid_pixels_in_row_major_order(self):
        nodata = TEST_INPUT_NODATA
        pixels = self.pixels(FFMC=[[1, nodata], [3, 4]], WIND_SPEED=[[10, 20], [30, 40]])

        assert pixels[FFMC].tolist() == [1, 3, 4]
        assert pixels[WIND_SPEED].tolist() == [10, 30, 40]

    def test_latitude_and_month_have_one_value_per_valid_pixel(self):
        pixels = self.pixels(FFMC=[[TEST_INPUT_NODATA, 80], [80, 80]])

        assert pixels.latitude.shape == (3,)
        assert pixels.month.tolist() == [WHEN.month] * 3

    def test_no_valid_pixels_gives_an_all_nodata_output(self):
        calculator = ISICalculator()
        datasets = {
            param: create_test_wps_dataset(
                param.value, np.full((2, 2), TEST_INPUT_NODATA, dtype=np.float32)
            )
            for param in calculator.all_inputs
        }

        output = calculator.calculate(datasets, WHEN)

        assert (output == SFMS_NO_DATA).all()
