"""Tests for the SFMS FWI steps."""

from datetime import date, datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest
from pytest_mock import MockerFixture
from wps_shared.db.models.sfms_run import SFMSRunLogJobName
from wps_shared.run_type import RunType
from wps_shared.sfms.raster_addresser import (
    FWIParameter,
)

from wps_sfms.cadence import DAILY
from wps_sfms.fwi_step import (
    DAILY_FWI,
    HOURLY_FWI,
    FWIGraph,
    calculate_fwi,
    daily_index_datetime,
    interpolate_fwi,
    missing_seed_keys,
    step_is_complete,
)
from wps_sfms.processors.fwi_calculators import (
    BUICalculator,
    FFMCCalculator,
    FWIFinalCalculator,
    ISICalculator,
)
from wps_sfms.sfmsng_raster_addresser import SFMSNGRasterAddresser
from wps_sfms.tests.run_test_utils import (
    WEATHER_KEYS,
    a_run,
    station_weather,
)

# manifest keys strip this bucket's GDAL prefix
pytestmark = pytest.mark.usefixtures("some_bucket")


def stub_fwi_addresser(addresser: MagicMock) -> None:
    """Give an addresser realistic index and FWI input keys for the given run."""

    def index_key(datetime_utc, fwi_param, run_type, cadence=DAILY):
        return f"sfms_ng/{run_type.value}/{cadence.raster_path(datetime_utc, fwi_param.value)}"

    addresser.get_index_key.side_effect = index_key
    addresser.gdal_path.side_effect = lambda key: f"/vsis3/some bucket/{key}"
    # the real FWI input builder, over the stubbed key helpers
    addresser.get_fwi_inputs.side_effect = lambda *args: SFMSNGRasterAddresser.get_fwi_inputs(
        addresser, *args
    )


@pytest.mark.anyio
async def test_fwi_calculation_step_records_seed_rasters_and_outputs(
    mocker: MockerFixture, tracked_jobs
):
    addresser = MagicMock()
    stub_fwi_addresser(addresser)
    s3_client = MagicMock()
    s3_client.all_objects_exist = AsyncMock(return_value=True)
    fwi_processor = MagicMock()
    fwi_processor.calculate_index = AsyncMock()
    mocker.patch("wps_sfms.fwi_step.FWIProcessor", return_value=fwi_processor)
    run = a_run(addresser=addresser, s3_client=s3_client)

    fwi_keys = await calculate_fwi(run, DAILY_FWI, WEATHER_KEYS)

    manifest = run.manifest
    assert fwi_keys == {
        param: f"sfms_ng/actual/2025/07/04/{param.value}_20250704.tif" for param in FWIParameter
    }
    # ISI reads the same-day FFMC the step just calculated, not a seed
    isi_inputs = fwi_processor.calculate_index.await_args_list[3].args[3]
    assert isi_inputs.index_keys == {
        FWIParameter.FFMC: "/vsis3/some bucket/sfms_ng/actual/2025/07/04/ffmc_20250704.tif"
    }
    assert manifest.input.seed_rasters == {
        "ffmc": "sfms_ng/actual/2025/07/03/ffmc_20250703.tif",
        "dmc": "sfms_ng/actual/2025/07/03/dmc_20250703.tif",
        "dc": "sfms_ng/actual/2025/07/03/dc_20250703.tif",
    }
    assert manifest.output.fwi == {
        "ffmc": "sfms_ng/actual/2025/07/04/ffmc_20250704.tif",
        "dmc": "sfms_ng/actual/2025/07/04/dmc_20250704.tif",
        "dc": "sfms_ng/actual/2025/07/04/dc_20250704.tif",
        "isi": "sfms_ng/actual/2025/07/04/isi_20250704.tif",
        "bui": "sfms_ng/actual/2025/07/04/bui_20250704.tif",
        "fwi": "sfms_ng/actual/2025/07/04/fwi_20250704.tif",
    }


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("seed_actual_date", "seed_run_type"),
    [(date(2025, 7, 3), "actual"), (date(2025, 7, 2), "forecast")],
    ids=["day after the latest actual", "later forecast day"],
)
async def test_forecast_seeds_from_the_latest_actual_then_from_forecasts(
    mocker: MockerFixture, tracked_jobs, seed_actual_date: date, seed_run_type: str
):
    addresser = MagicMock()
    stub_fwi_addresser(addresser)
    s3_client = MagicMock()
    s3_client.all_objects_exist = AsyncMock(return_value=True)
    fwi_processor = MagicMock()
    fwi_processor.calculate_index = AsyncMock()
    mocker.patch("wps_sfms.fwi_step.FWIProcessor", return_value=fwi_processor)
    run = a_run(
        run_type=RunType.FORECAST,
        addresser=addresser,
        s3_client=s3_client,
        seed_actual_date=seed_actual_date,
    )

    await calculate_fwi(run, DAILY_FWI, WEATHER_KEYS)

    assert run.manifest.input.seed_rasters == {
        param: f"sfms_ng/{seed_run_type}/2025/07/03/{param}_20250703.tif"
        for param in ("ffmc", "dmc", "dc")
    }


@pytest.mark.anyio
async def test_fwi_calculation_step_skips_fwi_when_seeds_are_missing(mocker: MockerFixture):
    addresser = MagicMock()
    stub_fwi_addresser(addresser)
    s3_client = MagicMock()
    s3_client.all_objects_exist = AsyncMock(return_value=False)
    fwi_processor = MagicMock()
    fwi_processor.calculate_index = AsyncMock()
    mocker.patch("wps_sfms.fwi_step.FWIProcessor", return_value=fwi_processor)
    run = a_run(addresser=addresser, s3_client=s3_client)

    fwi_keys = await calculate_fwi(run, DAILY_FWI, WEATHER_KEYS)

    assert fwi_keys is None
    fwi_processor.calculate_index.assert_not_awaited()
    assert run.manifest.input.seed_rasters == {}
    assert run.manifest.output.fwi == {}


@pytest.mark.anyio
async def test_fwi_interpolation_step_derives_isi_bui_and_fwi_from_the_interpolated_codes(
    mocker: MockerFixture, tracked_jobs
):
    addresser = MagicMock()
    stub_fwi_addresser(addresser)
    addresser.get_mask_key.return_value = "/vsis3/some bucket/sfms/static/bc_mask.tif"
    interpolator = mocker.patch("wps_sfms.fwi_step.Interpolator").return_value
    interpolator.process = AsyncMock()
    fwi_processor = MagicMock()
    fwi_processor.calculate_index = AsyncMock()
    mocker.patch("wps_sfms.fwi_step.FWIProcessor", return_value=fwi_processor)
    run = a_run(addresser=addresser)

    fwi_keys = await interpolate_fwi(run, DAILY_FWI, station_weather(), WEATHER_KEYS)

    def today(param: FWIParameter) -> str:
        return f"sfms_ng/actual/2025/07/04/{param.value}_20250704.tif"

    assert fwi_keys == {param: today(param) for param in FWIParameter}
    # FFMC, DMC and DC are reset from station weather, then ISI, BUI and FWI derive from them
    assert tracked_jobs == [
        SFMSRunLogJobName.FFMC_INTERPOLATION,
        SFMSRunLogJobName.DMC_INTERPOLATION,
        SFMSRunLogJobName.DC_INTERPOLATION,
        SFMSRunLogJobName.ISI_CALCULATION,
        SFMSRunLogJobName.BUI_CALCULATION,
        SFMSRunLogJobName.FWI_CALCULATION,
    ]
    isi_inputs, bui_inputs, fwi_inputs = (
        call.args[3] for call in fwi_processor.calculate_index.await_args_list
    )
    gdal = "/vsis3/some bucket/"
    assert isi_inputs.index_keys == {FWIParameter.FFMC: gdal + today(FWIParameter.FFMC)}
    assert bui_inputs.index_keys == {
        FWIParameter.DMC: gdal + today(FWIParameter.DMC),
        FWIParameter.DC: gdal + today(FWIParameter.DC),
    }
    assert fwi_inputs.index_keys == {
        FWIParameter.ISI: gdal + today(FWIParameter.ISI),
        FWIParameter.BUI: gdal + today(FWIParameter.BUI),
    }
    # no previous-day seeds are read when the codes are interpolated
    assert run.manifest.input.seed_rasters == {}
    assert run.manifest.input.static_rasters == {"mask": "sfms/static/bc_mask.tif"}
    assert run.manifest.output.fwi == {param.value: today(param) for param in FWIParameter}


@pytest.mark.anyio
@pytest.mark.parametrize("missing_param", [FWIParameter.FFMC, FWIParameter.DMC, FWIParameter.DC])
async def test_missing_seed_keys_returns_only_missing_keys(missing_param: FWIParameter):
    addresser = MagicMock()
    addresser.get_index_key.side_effect = lambda dt, param, run_type, cadence: (
        f"{run_type.value}_{param.value}_{dt:%Y%m%d}.tif"
    )
    missing_key = f"actual_{missing_param.value}_20240703.tif"
    s3_client = MagicMock()
    s3_client.all_objects_exist = AsyncMock(side_effect=lambda key: key != missing_key)
    datetime_to_process = datetime(2024, 7, 4, 20, tzinfo=timezone.utc)

    missing = await missing_seed_keys(
        DAILY_FWI, datetime_to_process, addresser, s3_client, RunType.ACTUAL
    )

    assert missing == [f"{missing_param.value}={missing_key}"]


@pytest.mark.parametrize(
    "graph,carried_forward",
    [
        (DAILY_FWI, (FWIParameter.FFMC, FWIParameter.DMC, FWIParameter.DC)),
        (HOURLY_FWI, (FWIParameter.FFMC,)),
    ],
    ids=["daily", "hourly"],
)
def test_graphs_carry_forward_the_indices_whose_equations_read_themselves(graph, carried_forward):
    assert graph.carried_forward == carried_forward


@pytest.mark.parametrize(
    "graph,external_inputs",
    [(DAILY_FWI, ()), (HOURLY_FWI, (FWIParameter.BUI,))],
    ids=["daily", "hourly"],
)
def test_inputs_no_equation_calculates_are_fed_from_outside_the_graph(graph, external_inputs):
    assert graph.external_inputs == external_inputs


@pytest.mark.parametrize("graph", [DAILY_FWI, HOURLY_FWI], ids=["daily", "hourly"])
def test_equations_run_after_the_equations_that_feed_them(graph: FWIGraph):
    position = {equation.fwi_param: i for i, equation in enumerate(graph.order)}

    assert set(position) == {e.fwi_param for e in graph.equations}
    for equation in graph.order:
        for param in equation.required_index_params:
            if param in position and param != equation.fwi_param:
                assert position[param] < position[equation.fwi_param]


def test_equations_are_ordered_by_their_inputs_not_by_how_they_are_listed():
    graph = FWIGraph(
        cadence=DAILY,
        equations=(FWIFinalCalculator(), BUICalculator(), ISICalculator(), FFMCCalculator()),
        job_names={},
        interpolation_job_names={},
    )

    order = [equation.fwi_param for equation in graph.order]

    assert order.index(FWIParameter.FFMC) < order.index(FWIParameter.ISI)
    assert order.index(FWIParameter.ISI) < order.index(FWIParameter.FWI)
    assert order.index(FWIParameter.BUI) < order.index(FWIParameter.FWI)
    # BUI's DMC and DC aren't calculated in this graph, so they're fed from outside it
    assert graph.external_inputs == (FWIParameter.DMC, FWIParameter.DC)


@pytest.mark.parametrize(
    "hour,daily_date",
    [(0, date(2025, 7, 3)), (19, date(2025, 7, 3)), (20, date(2025, 7, 4)), (23, date(2025, 7, 4))],
)
def test_hours_read_the_daily_indices_of_the_day_before_until_20_utc(hour: int, daily_date: date):
    when = datetime(2025, 7, 4, hour, tzinfo=timezone.utc)

    assert daily_index_datetime(when).date() == daily_date


@pytest.mark.anyio
@pytest.mark.parametrize(
    "hour,previous_hour,daily_bui",
    [
        (21, "hourly/2025/07/04/20/ffmc_2025070420", "2025/07/04/bui_20250704"),
        (0, "hourly/2025/07/03/23/ffmc_2025070323", "2025/07/03/bui_20250703"),
    ],
    ids=["after 20 UTC", "midnight"],
)
async def test_hourly_fwi_calculates_forward_from_the_last_hour_and_the_daily_bui(
    mocker: MockerFixture, tracked_jobs, hour: int, previous_hour: str, daily_bui: str
):
    addresser = MagicMock()
    stub_fwi_addresser(addresser)
    s3_client = MagicMock()
    s3_client.all_objects_exist = AsyncMock(return_value=True)
    fwi_processor = MagicMock()
    fwi_processor.calculate_index = AsyncMock()
    mocker.patch("wps_sfms.fwi_step.FWIProcessor", return_value=fwi_processor)
    when = datetime(2025, 7, 4, hour, tzinfo=timezone.utc)
    run = a_run(
        hour=hour,
        addresser=addresser,
        s3_client=s3_client,
        seed_actual_date=(when - timedelta(hours=1)).date(),
    )

    fwi_keys = await calculate_fwi(run, HOURLY_FWI, WEATHER_KEYS)

    def this_hour(param: FWIParameter) -> str:
        return f"sfms_ng/actual/hourly/2025/07/04/{hour:02d}/{param.value}_20250704{hour:02d}.tif"

    gdal = "/vsis3/some bucket/"
    assert run.manifest.input.seed_rasters == {
        "ffmc": f"sfms_ng/actual/{previous_hour}.tif",
        "bui": f"sfms_ng/actual/{daily_bui}.tif",
    }
    assert tracked_jobs == [
        SFMSRunLogJobName.HOURLY_FFMC_CALCULATION,
        SFMSRunLogJobName.HOURLY_ISI_CALCULATION,
        SFMSRunLogJobName.HOURLY_FWI_CALCULATION,
    ]
    ffmc_inputs, isi_inputs, fwi_inputs = (
        call.args[3] for call in fwi_processor.calculate_index.await_args_list
    )
    assert ffmc_inputs.index_keys == {
        FWIParameter.FFMC: f"{gdal}sfms_ng/actual/{previous_hour}.tif"
    }
    assert isi_inputs.index_keys == {FWIParameter.FFMC: gdal + this_hour(FWIParameter.FFMC)}
    assert fwi_inputs.index_keys == {
        FWIParameter.ISI: gdal + this_hour(FWIParameter.ISI),
        FWIParameter.BUI: f"{gdal}sfms_ng/actual/{daily_bui}.tif",
    }
    assert fwi_keys == {
        param: this_hour(param) for param in (FWIParameter.FFMC, FWIParameter.ISI, FWIParameter.FWI)
    }


@pytest.mark.anyio
async def test_hourly_fwi_is_skipped_when_the_daily_bui_is_missing(mocker: MockerFixture):
    addresser = MagicMock()
    stub_fwi_addresser(addresser)
    s3_client = MagicMock()
    s3_client.all_objects_exist = AsyncMock(side_effect=lambda key: "bui" not in key)
    fwi_processor = MagicMock()
    fwi_processor.calculate_index = AsyncMock()
    mocker.patch("wps_sfms.fwi_step.FWIProcessor", return_value=fwi_processor)
    run = a_run(
        hour=21, addresser=addresser, s3_client=s3_client, seed_actual_date=date(2025, 7, 4)
    )

    fwi_keys = await calculate_fwi(run, HOURLY_FWI, WEATHER_KEYS)

    assert fwi_keys is None
    fwi_processor.calculate_index.assert_not_awaited()


@pytest.mark.anyio
async def test_hourly_interpolation_resets_ffmc_from_stations_and_reads_the_daily_bui(
    mocker: MockerFixture, tracked_jobs
):
    addresser = MagicMock()
    stub_fwi_addresser(addresser)
    addresser.get_mask_key.return_value = "/vsis3/some bucket/sfms/static/bc_mask.tif"
    s3_client = MagicMock()
    s3_client.all_objects_exist = AsyncMock(return_value=True)
    interpolator = mocker.patch("wps_sfms.fwi_step.Interpolator").return_value
    interpolator.process = AsyncMock()
    fwi_processor = MagicMock()
    fwi_processor.calculate_index = AsyncMock()
    mocker.patch("wps_sfms.fwi_step.FWIProcessor", return_value=fwi_processor)
    run = a_run(hour=3, addresser=addresser, s3_client=s3_client, seed_actual_date=date(2025, 7, 4))

    fwi_keys = await interpolate_fwi(run, HOURLY_FWI, station_weather(), WEATHER_KEYS)

    def this_hour(param: FWIParameter) -> str:
        return f"sfms_ng/actual/hourly/2025/07/04/03/{param.value}_2025070403.tif"

    assert tracked_jobs == [
        SFMSRunLogJobName.HOURLY_FFMC_INTERPOLATION,
        SFMSRunLogJobName.HOURLY_ISI_CALCULATION,
        SFMSRunLogJobName.HOURLY_FWI_CALCULATION,
    ]
    # only the daily BUI is a seed: FFMC comes from the stations, not the previous hour
    daily_bui = "sfms_ng/actual/2025/07/03/bui_20250703.tif"
    assert run.manifest.input.seed_rasters == {"bui": daily_bui}
    isi_inputs, fwi_inputs = (
        call.args[3] for call in fwi_processor.calculate_index.await_args_list
    )
    gdal = "/vsis3/some bucket/"
    assert isi_inputs.index_keys == {FWIParameter.FFMC: gdal + this_hour(FWIParameter.FFMC)}
    assert fwi_inputs.index_keys == {
        FWIParameter.ISI: gdal + this_hour(FWIParameter.ISI),
        FWIParameter.BUI: gdal + daily_bui,
    }
    assert fwi_keys == {
        param: this_hour(param) for param in (FWIParameter.FFMC, FWIParameter.ISI, FWIParameter.FWI)
    }


@pytest.mark.anyio
async def test_hourly_interpolation_is_skipped_when_the_daily_bui_is_missing(
    mocker: MockerFixture,
):
    addresser = MagicMock()
    stub_fwi_addresser(addresser)
    s3_client = MagicMock()
    s3_client.all_objects_exist = AsyncMock(return_value=False)
    interpolator = mocker.patch("wps_sfms.fwi_step.Interpolator").return_value
    interpolator.process = AsyncMock()
    run = a_run(hour=3, addresser=addresser, s3_client=s3_client, seed_actual_date=date(2025, 7, 4))

    fwi_keys = await interpolate_fwi(run, HOURLY_FWI, station_weather(), WEATHER_KEYS)

    assert fwi_keys is None
    interpolator.process.assert_not_awaited()
    assert run.manifest.failed_step == "fwi_seed_check"


@pytest.mark.anyio
@pytest.mark.parametrize("existing", [3, 2], ids=["all three indices", "ISI missing"])
async def test_a_step_is_complete_when_all_its_indices_exist(existing: int):
    addresser = MagicMock()
    stub_fwi_addresser(addresser)
    when = datetime(2025, 7, 4, 3, tzinfo=timezone.utc)
    present = {
        addresser.get_index_key(when, param, RunType.ACTUAL, HOURLY_FWI.cadence)
        for param in (FWIParameter.FFMC, FWIParameter.FWI, FWIParameter.ISI)[:existing]
    }
    s3_client = MagicMock()
    s3_client.all_objects_exist = AsyncMock(side_effect=lambda *keys: set(keys) <= present)

    complete = await step_is_complete(HOURLY_FWI, when, addresser, s3_client, RunType.ACTUAL)

    assert complete is (existing == 3)
