"""Tests for the FWI index steps."""

from unittest.mock import AsyncMock, MagicMock

import pytest
from pytest_mock import MockerFixture
from wps_shared.db.models.sfms_run import SFMSRunLogJobName
from wps_shared.run_type import RunType
from wps_shared.sfms.cadence import HOURLY_CADENCE
from wps_shared.sfms.raster_addresser import FWIParameter
from wps_shared.sfms.raster_addresser import SFMSInterpolatedWeatherParameter as WeatherParameter

from wps_sfms.processors.fwi_calculators import (
    BUICalculator,
    DMCCalculator,
    FFMCCalculator,
    FWIFinalCalculator,
    HourlyFFMCCalculator,
    ISICalculator,
)
from wps_sfms.sfmsng_raster_addresser import SFMSNGRasterAddresser
from wps_sfms.steps.fwi import (
    calculate_bui,
    calculate_dmc,
    calculate_ffmc,
    calculate_fwi,
    calculate_hourly_ffmc,
    calculate_hourly_fwi,
    calculate_isi,
    interpolate_dmc_from_stations,
    interpolate_hourly_ffmc_from_stations,
)
from wps_sfms.steps.weather import WeatherKeys
from wps_sfms.tests.run_test_utils import WEATHER_KEYS, a_run, station_weather

# manifest keys strip this bucket's GDAL prefix
pytestmark = pytest.mark.usefixtures("some_bucket")

GDAL = "/vsis3/some bucket/"
WEATHER = WeatherKeys(
    temperature=WEATHER_KEYS[WeatherParameter.TEMP],
    relative_humidity=WEATHER_KEYS[WeatherParameter.RH],
    wind_speed=WEATHER_KEYS[WeatherParameter.WIND_SPEED],
    wind_direction=WEATHER_KEYS[WeatherParameter.WIND_DIRECTION],
    precipitation=WEATHER_KEYS[WeatherParameter.PRECIP],
)
YESTERDAY_FFMC = "sfms_ng/actual/2025/07/03/ffmc_20250703.tif"
YESTERDAY_DMC = "sfms_ng/actual/2025/07/03/dmc_20250703.tif"


def today(index: FWIParameter, run_type: RunType = RunType.ACTUAL) -> str:
    """The key of ``index`` the daily step on 2025-07-04 writes."""
    return f"sfms_ng/{run_type.value}/2025/07/04/{index.value}_20250704.tif"


def this_hour(index: FWIParameter) -> str:
    """The key of ``index`` the hourly actual step at 03:00 on 2025-07-04 writes."""
    return f"sfms_ng/actual/hourly/2025/07/04/03/{index.value}_2025070403.tif"


def a_fwi_run(**kwargs):
    """A run naming its keys with the real addresser."""
    addresser = MagicMock(wraps=SFMSNGRasterAddresser())
    addresser.get_mask_key.return_value = f"{GDAL}sfms/static/bc_mask.tif"
    return a_run(addresser=addresser, **kwargs)


@pytest.fixture
def fwi_processor(mocker: MockerFixture) -> MagicMock:
    processor = MagicMock()
    processor.calculate_index = AsyncMock()
    mocker.patch("wps_sfms.steps.fwi.FWIProcessor", return_value=processor)
    return processor


@pytest.fixture
def interpolator(mocker: MockerFixture) -> MagicMock:
    interpolator = mocker.patch("wps_sfms.steps.fwi.Interpolator").return_value
    interpolator.process = AsyncMock()
    return interpolator


def calculated(fwi_processor: MagicMock):
    """The calculator and inputs of the one index calculated."""
    fwi_processor.calculate_index.assert_awaited_once()
    _s3_client, _datasets, calculator, inputs = fwi_processor.calculate_index.await_args.args
    return calculator, inputs


@pytest.mark.anyio
async def test_ffmc_calculates_forward_from_the_previous_ffmc_and_records_it_as_a_seed(
    fwi_processor, tracked_jobs
):
    run = a_fwi_run()

    ffmc = await calculate_ffmc(run, WEATHER, YESTERDAY_FFMC)

    calculator, inputs = calculated(fwi_processor)
    assert isinstance(calculator, FFMCCalculator)
    assert inputs.index_keys == {FWIParameter.FFMC: GDAL + YESTERDAY_FFMC}
    assert inputs.weather_keys == {
        parameter: GDAL + WEATHER_KEYS[parameter]
        for parameter in (
            WeatherParameter.TEMP,
            WeatherParameter.RH,
            WeatherParameter.WIND_SPEED,
            WeatherParameter.PRECIP,
        )
    }
    assert ffmc == inputs.output_key == today(FWIParameter.FFMC)
    assert tracked_jobs == [SFMSRunLogJobName.FFMC_CALCULATION]
    assert run.manifest.input.seed_rasters == {"ffmc": YESTERDAY_FFMC}
    assert run.manifest.output.fwi == {"ffmc": ffmc}


@pytest.mark.anyio
async def test_dmc_reads_no_wind(fwi_processor, tracked_jobs):
    run = a_fwi_run(run_type=RunType.FORECAST)

    dmc = await calculate_dmc(run, WEATHER, YESTERDAY_DMC)

    calculator, inputs = calculated(fwi_processor)
    assert isinstance(calculator, DMCCalculator)
    assert set(inputs.weather_keys) == {
        WeatherParameter.TEMP,
        WeatherParameter.RH,
        WeatherParameter.PRECIP,
    }
    # a forecast writes forecasts, whatever its seed was
    assert dmc == today(FWIParameter.DMC, RunType.FORECAST)
    assert inputs.run_type == RunType.FORECAST


@pytest.mark.anyio
@pytest.mark.parametrize(
    "calculate,calculator_class,index_keys,job_name",
    [
        (
            lambda run: calculate_isi(run, today(FWIParameter.FFMC), WEATHER.wind_speed),
            ISICalculator,
            {FWIParameter.FFMC: today(FWIParameter.FFMC)},
            SFMSRunLogJobName.ISI_CALCULATION,
        ),
        (
            lambda run: calculate_bui(run, today(FWIParameter.DMC), today(FWIParameter.DC)),
            BUICalculator,
            {FWIParameter.DMC: today(FWIParameter.DMC), FWIParameter.DC: today(FWIParameter.DC)},
            SFMSRunLogJobName.BUI_CALCULATION,
        ),
        (
            lambda run: calculate_fwi(run, today(FWIParameter.ISI), today(FWIParameter.BUI)),
            FWIFinalCalculator,
            {FWIParameter.ISI: today(FWIParameter.ISI), FWIParameter.BUI: today(FWIParameter.BUI)},
            SFMSRunLogJobName.FWI_CALCULATION,
        ),
    ],
    ids=["isi", "bui", "fwi"],
)
async def test_isi_bui_and_fwi_read_this_steps_indices_which_arent_seeds(
    fwi_processor, tracked_jobs, calculate, calculator_class, index_keys, job_name
):
    run = a_fwi_run()

    output_key = await calculate(run)

    calculator, inputs = calculated(fwi_processor)
    assert isinstance(calculator, calculator_class)
    assert inputs.index_keys == {index: GDAL + key for index, key in index_keys.items()}
    assert output_key == today(calculator.fwi_param)
    assert tracked_jobs == [job_name]
    assert run.manifest.input.seed_rasters == {}
    assert run.manifest.output.fwi == {calculator.fwi_param.value: output_key}


@pytest.mark.anyio
async def test_dmc_from_stations_is_interpolated_and_reads_no_seed(interpolator, tracked_jobs):
    run = a_fwi_run()

    dmc = await interpolate_dmc_from_stations(run, station_weather())

    assert dmc == today(FWIParameter.DMC)
    interpolator.process.assert_awaited_once_with(
        run.s3_client, run.base_fuel_raster_path, today(FWIParameter.DMC)
    )
    assert tracked_jobs == [SFMSRunLogJobName.DMC_INTERPOLATION]
    assert run.manifest.input.seed_rasters == {}
    assert run.manifest.input.static_rasters == {"mask": "sfms/static/bc_mask.tif"}
    assert run.manifest.output.fwi == {"dmc": dmc}


@pytest.mark.anyio
async def test_hourly_ffmc_uses_the_hourly_equation_and_job(fwi_processor, tracked_jobs):
    run = a_fwi_run(hour=3, cadence=HOURLY_CADENCE)
    previous_hour_ffmc = "sfms_ng/actual/hourly/2025/07/04/02/ffmc_2025070402.tif"

    ffmc = await calculate_hourly_ffmc(run, WEATHER, previous_hour_ffmc)

    calculator, _inputs = calculated(fwi_processor)
    assert isinstance(calculator, HourlyFFMCCalculator)
    assert ffmc == this_hour(FWIParameter.FFMC)
    assert tracked_jobs == [SFMSRunLogJobName.HOURLY_FFMC_CALCULATION]
    assert run.manifest.input.seed_rasters == {"ffmc": previous_hour_ffmc}


@pytest.mark.anyio
async def test_hourly_ffmc_from_stations_is_tracked_as_the_hourly_job(interpolator, tracked_jobs):
    run = a_fwi_run(hour=3, cadence=HOURLY_CADENCE)

    ffmc = await interpolate_hourly_ffmc_from_stations(run, station_weather())

    assert ffmc == this_hour(FWIParameter.FFMC)
    assert tracked_jobs == [SFMSRunLogJobName.HOURLY_FFMC_INTERPOLATION]


@pytest.mark.anyio
async def test_hourly_fwi_reads_the_daily_bui_as_a_seed(fwi_processor, tracked_jobs):
    run = a_fwi_run(hour=3, cadence=HOURLY_CADENCE)
    daily_bui = "sfms_ng/actual/2025/07/03/bui_20250703.tif"

    fwi = await calculate_hourly_fwi(run, this_hour(FWIParameter.ISI), daily_bui)

    _calculator, inputs = calculated(fwi_processor)
    assert inputs.index_keys == {
        FWIParameter.ISI: GDAL + this_hour(FWIParameter.ISI),
        FWIParameter.BUI: GDAL + daily_bui,
    }
    assert fwi == this_hour(FWIParameter.FWI)
    assert tracked_jobs == [SFMSRunLogJobName.HOURLY_FWI_CALCULATION]
    assert run.manifest.input.seed_rasters == {"bui": daily_bui}


@pytest.mark.anyio
async def test_a_failed_calculation_is_recorded_but_its_output_isnt(fwi_processor, tracked_jobs):
    fwi_processor.calculate_index.side_effect = RuntimeError("ffmc failed")
    run = a_fwi_run()

    with pytest.raises(RuntimeError, match="ffmc failed"):
        await calculate_ffmc(run, WEATHER, YESTERDAY_FFMC)

    assert run.manifest.failed_step == SFMSRunLogJobName.FFMC_CALCULATION.value
    assert run.manifest.output.fwi == {}
