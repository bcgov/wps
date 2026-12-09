"""Tests for the FWI graphs."""

from datetime import date, datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest
from pytest_mock import MockerFixture
from wps_shared.db.models.sfms_run import SFMSRunLogJobName
from wps_shared.run_type import RunType
from wps_shared.sfms.cadence import DAILY_CADENCE, HOURLY_CADENCE
from wps_shared.sfms.raster_addresser import FWIParameter

from wps_sfms.fwi_graph import DAILY_FWI_GRAPH, HOURLY_FWI_GRAPH, FWIGraph, FWINode, StationReset
from wps_sfms.interpolation.field import build_ffmc_field
from wps_sfms.processors.fwi_calculators import (
    FFMCCalculator,
    FWIFinalCalculator,
    ISICalculator,
)
from wps_sfms.sfmsng_raster_addresser import SFMSNGRasterAddresser
from wps_sfms.tests.run_test_utils import WEATHER_KEYS, a_run, station_weather

FFMC_RESET = StationReset(SFMSRunLogJobName.FFMC_INTERPOLATION, build_ffmc_field)


@pytest.mark.parametrize(
    "graph,previous_value_indices",
    [
        (DAILY_FWI_GRAPH, (FWIParameter.FFMC, FWIParameter.DMC, FWIParameter.DC)),
        (HOURLY_FWI_GRAPH, (FWIParameter.FFMC,)),
    ],
    ids=["daily", "hourly"],
)
def test_previous_value_indices_are_the_ones_whose_equations_read_themselves(
    graph, previous_value_indices
):
    assert graph.previous_value_indices == previous_value_indices


@pytest.mark.parametrize(
    "graph,daily_seeds",
    [(DAILY_FWI_GRAPH, ()), (HOURLY_FWI_GRAPH, (FWIParameter.BUI,))],
    ids=["daily", "hourly"],
)
def test_only_the_hourly_graph_has_daily_seeds(graph, daily_seeds):
    assert graph.daily_seeds == daily_seeds


@pytest.mark.parametrize("graph", [DAILY_FWI_GRAPH, HOURLY_FWI_GRAPH], ids=["daily", "hourly"])
def test_equations_run_after_the_equations_that_feed_them(graph: FWIGraph):
    position = {node.fwi_param: i for i, node in enumerate(graph.nodes)}

    for node in graph.nodes:
        for param in node.equation.required_index_params:
            if param in position and param != node.fwi_param:
                assert position[param] < position[node.fwi_param]


@pytest.mark.parametrize(
    "graph,expected_order",
    [
        (
            DAILY_FWI_GRAPH,
            (
                FWIParameter.FFMC,
                FWIParameter.DMC,
                FWIParameter.DC,
                FWIParameter.ISI,
                FWIParameter.BUI,
                FWIParameter.FWI,
            ),
        ),
        (HOURLY_FWI_GRAPH, (FWIParameter.FFMC, FWIParameter.ISI, FWIParameter.FWI)),
    ],
    ids=["daily", "hourly"],
)
def test_equations_run_in_the_order_of_the_fwi_system(graph: FWIGraph, expected_order):
    assert tuple(node.fwi_param for node in graph.nodes) == expected_order


def test_an_equation_listed_before_its_inputs_are_calculated_is_rejected():
    # FWI reads ISI, which is only calculated after it
    fwi_before_isi = (
        FWINode(FWIFinalCalculator(), SFMSRunLogJobName.FWI_CALCULATION),
        FWINode(ISICalculator(), SFMSRunLogJobName.ISI_CALCULATION),
    )

    with pytest.raises(ValueError, match="fwi reads isi before it's calculated"):
        FWIGraph(HOURLY_CADENCE, fwi_before_isi, daily_seeds=(FWIParameter.BUI,))


def test_an_index_reading_its_previous_value_needs_a_station_reset():
    calculator, job_name = FFMCCalculator(), SFMSRunLogJobName.FFMC_CALCULATION

    nodes = (FWINode(calculator, job_name),)

    with pytest.raises(ValueError, match="ffmc reads its previous value but has no station reset"):
        FWIGraph(DAILY_CADENCE, nodes)


def test_only_an_index_reading_its_previous_value_has_a_station_reset():
    calculator, job_name = ISICalculator(), SFMSRunLogJobName.ISI_CALCULATION

    nodes = (FWINode(calculator, job_name, FFMC_RESET),)

    with pytest.raises(
        ValueError, match="isi has a station reset but doesn't read its previous value"
    ):
        FWIGraph(DAILY_CADENCE, nodes)


def test_an_equation_can_only_read_its_own_previous_value():
    class ISIFromThePreviousFFMC(ISICalculator):
        previous_step_inputs = (FWIParameter.FFMC,)

    calculator, job_name = ISIFromThePreviousFFMC(), SFMSRunLogJobName.ISI_CALCULATION

    nodes = (FWINode(calculator, job_name),)

    with pytest.raises(ValueError, match="isi can only read its own previous value, not ffmc"):
        FWIGraph(HOURLY_CADENCE, nodes)


def test_each_index_has_one_equation():
    isi = FWINode(ISICalculator(), SFMSRunLogJobName.ISI_CALCULATION)

    with pytest.raises(ValueError, match="exactly one equation"):
        FWIGraph(DAILY_CADENCE, (isi, isi))


@pytest.mark.parametrize(
    "daily_seeds,error",
    [
        ((), "fwi reads bui before it's calculated"),
        ((FWIParameter.BUI, FWIParameter.DMC), r"No equation reads daily seeds \['dmc'\]"),
    ],
    ids=["undeclared", "declared but not read"],
)
def test_daily_seeds_are_exactly_the_inputs_no_equation_calculates(daily_seeds, error: str):
    # FWI reads ISI, calculated here, and BUI, which isn't
    nodes = (
        FWINode(FFMCCalculator(), SFMSRunLogJobName.FFMC_CALCULATION, FFMC_RESET),
        FWINode(ISICalculator(), SFMSRunLogJobName.ISI_CALCULATION),
        FWINode(FWIFinalCalculator(), SFMSRunLogJobName.FWI_CALCULATION),
    )

    with pytest.raises(ValueError, match=error):
        FWIGraph(HOURLY_CADENCE, nodes, daily_seeds)


@pytest.mark.parametrize("graph", [DAILY_FWI_GRAPH, HOURLY_FWI_GRAPH], ids=["daily", "hourly"])
def test_every_previous_value_index_can_be_reset_from_stations(graph: FWIGraph):
    resets = {node.fwi_param for node in graph.nodes if node.reset is not None}

    assert resets == set(graph.previous_value_indices)


# manifest keys strip this bucket's GDAL prefix
pytestmark = pytest.mark.usefixtures("some_bucket")


def stub_fwi_addresser(addresser: MagicMock) -> None:
    """Give an addresser realistic index and FWI input keys for the given run."""

    def index_key(datetime_utc, fwi_param, run_type, cadence=DAILY_CADENCE):
        return SFMSNGRasterAddresser().get_raster_key(
            datetime_utc, run_type, fwi_param.value, cadence
        )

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
    mocker.patch("wps_sfms.fwi_graph.FWIProcessor", return_value=fwi_processor)
    run = a_run(addresser=addresser, s3_client=s3_client)

    fwi_keys = await DAILY_FWI_GRAPH.execute(run, WEATHER_KEYS)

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
    mocker.patch("wps_sfms.fwi_graph.FWIProcessor", return_value=fwi_processor)
    run = a_run(
        run_type=RunType.FORECAST,
        addresser=addresser,
        s3_client=s3_client,
        seed_actual_date=seed_actual_date,
    )

    await DAILY_FWI_GRAPH.execute(run, WEATHER_KEYS)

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
    mocker.patch("wps_sfms.fwi_graph.FWIProcessor", return_value=fwi_processor)
    run = a_run(addresser=addresser, s3_client=s3_client)

    fwi_keys = await DAILY_FWI_GRAPH.execute(run, WEATHER_KEYS)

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
    interpolator = mocker.patch("wps_sfms.fwi_graph.Interpolator").return_value
    interpolator.process = AsyncMock()
    fwi_processor = MagicMock()
    fwi_processor.calculate_index = AsyncMock()
    mocker.patch("wps_sfms.fwi_graph.FWIProcessor", return_value=fwi_processor)
    run = a_run(addresser=addresser)

    fwi_keys = await DAILY_FWI_GRAPH.execute(
        run, WEATHER_KEYS, reset_observations=station_weather()
    )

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
    mocker.patch("wps_sfms.fwi_graph.FWIProcessor", return_value=fwi_processor)
    when = datetime(2025, 7, 4, hour, tzinfo=timezone.utc)
    run = a_run(
        hour=hour,
        addresser=addresser,
        s3_client=s3_client,
        seed_actual_date=(when - timedelta(hours=1)).date(),
    )

    fwi_keys = await HOURLY_FWI_GRAPH.execute(run, WEATHER_KEYS)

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
    mocker.patch("wps_sfms.fwi_graph.FWIProcessor", return_value=fwi_processor)
    run = a_run(
        hour=21, addresser=addresser, s3_client=s3_client, seed_actual_date=date(2025, 7, 4)
    )

    fwi_keys = await HOURLY_FWI_GRAPH.execute(run, WEATHER_KEYS)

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
    interpolator = mocker.patch("wps_sfms.fwi_graph.Interpolator").return_value
    interpolator.process = AsyncMock()
    fwi_processor = MagicMock()
    fwi_processor.calculate_index = AsyncMock()
    mocker.patch("wps_sfms.fwi_graph.FWIProcessor", return_value=fwi_processor)
    run = a_run(hour=3, addresser=addresser, s3_client=s3_client, seed_actual_date=date(2025, 7, 4))

    fwi_keys = await HOURLY_FWI_GRAPH.execute(
        run, WEATHER_KEYS, reset_observations=station_weather()
    )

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
    interpolator = mocker.patch("wps_sfms.fwi_graph.Interpolator").return_value
    interpolator.process = AsyncMock()
    run = a_run(hour=3, addresser=addresser, s3_client=s3_client, seed_actual_date=date(2025, 7, 4))

    fwi_keys = await HOURLY_FWI_GRAPH.execute(
        run, WEATHER_KEYS, reset_observations=station_weather()
    )

    assert fwi_keys is None
    interpolator.process.assert_not_awaited()
    assert run.manifest.failed_step == "fwi_seed_check"


@pytest.mark.parametrize(
    "graph,when,expected",
    [
        (
            DAILY_FWI_GRAPH,
            datetime(2025, 7, 4, 20, tzinfo=timezone.utc),
            {
                FWIParameter.FFMC: "sfms_ng/actual/2025/07/03/ffmc_20250703.tif",
                FWIParameter.DMC: "sfms_ng/actual/2025/07/03/dmc_20250703.tif",
                FWIParameter.DC: "sfms_ng/actual/2025/07/03/dc_20250703.tif",
            },
        ),
        (
            HOURLY_FWI_GRAPH,
            datetime(2025, 7, 4, 21, tzinfo=timezone.utc),
            {
                FWIParameter.FFMC: "sfms_ng/actual/hourly/2025/07/04/20/ffmc_2025070420.tif",
                FWIParameter.BUI: "sfms_ng/actual/2025/07/04/bui_20250704.tif",
            },
        ),
        (
            HOURLY_FWI_GRAPH,
            datetime(2025, 7, 4, 0, tzinfo=timezone.utc),
            {
                FWIParameter.FFMC: "sfms_ng/actual/hourly/2025/07/03/23/ffmc_2025070323.tif",
                FWIParameter.BUI: "sfms_ng/actual/2025/07/03/bui_20250703.tif",
            },
        ),
        (
            HOURLY_FWI_GRAPH,
            datetime(2025, 7, 4, 20, tzinfo=timezone.utc),
            {
                FWIParameter.FFMC: "sfms_ng/actual/hourly/2025/07/04/19/ffmc_2025070419.tif",
                FWIParameter.BUI: "sfms_ng/actual/2025/07/04/bui_20250704.tif",
            },
        ),
    ],
    ids=["daily", "hourly after 20 UTC", "hourly at midnight", "hourly at 20 UTC"],
)
def test_seed_keys_are_the_previous_steps_own_indices_and_the_daily_seeds(
    graph, when: datetime, expected
):
    keys = graph.raster_keys_for(when, RunType.ACTUAL, SFMSNGRasterAddresser()).seed_keys()

    assert keys == expected


@pytest.mark.anyio
@pytest.mark.parametrize("missing_param", [FWIParameter.FFMC, FWIParameter.DMC, FWIParameter.DC])
async def test_missing_seeds_are_only_the_ones_that_dont_exist(missing_param: FWIParameter):
    addresser = MagicMock()
    addresser.get_index_key.side_effect = lambda dt, param, run_type, cadence: (
        f"{run_type.value}_{param.value}_{dt:%Y%m%d}.tif"
    )
    missing_key = f"actual_{missing_param.value}_20240703.tif"
    s3_client = MagicMock()
    s3_client.all_objects_exist = AsyncMock(side_effect=lambda key: key != missing_key)
    datetime_to_process = datetime(2024, 7, 4, 20, tzinfo=timezone.utc)

    step = DAILY_FWI_GRAPH.raster_keys_for(datetime_to_process, RunType.ACTUAL, addresser)

    missing = await step.missing_seeds(s3_client)

    assert missing == [f"{missing_param.value}={missing_key}"]


@pytest.mark.anyio
@pytest.mark.parametrize(
    "graph,hour,expected",
    [
        (DAILY_FWI_GRAPH, 20, []),
        (HOURLY_FWI_GRAPH, 3, ["bui=sfms_ng/actual/2025/07/03/bui_20250703.tif"]),
        (HOURLY_FWI_GRAPH, 21, ["bui=sfms_ng/actual/2025/07/04/bui_20250704.tif"]),
    ],
    ids=["daily has none", "hourly before 20 UTC", "hourly after 20 UTC"],
)
async def test_missing_seeds_can_be_limited_to_the_daily_seeds(
    graph, hour: int, expected: list[str]
):
    s3_client = MagicMock()
    s3_client.all_objects_exist = AsyncMock(return_value=False)
    when = datetime(2025, 7, 4, hour, tzinfo=timezone.utc)

    step = graph.raster_keys_for(when, RunType.ACTUAL, SFMSNGRasterAddresser())

    missing = await step.missing_seeds(s3_client, graph.daily_seeds)

    assert missing == expected


@pytest.mark.anyio
@pytest.mark.parametrize("existing", [3, 2], ids=["all three indices", "ISI missing"])
async def test_a_step_is_complete_when_all_its_indices_exist(existing: int):
    addresser = SFMSNGRasterAddresser()
    when = datetime(2025, 7, 4, 3, tzinfo=timezone.utc)
    present = {
        addresser.get_index_key(when, param, RunType.ACTUAL, HOURLY_FWI_GRAPH.cadence)
        for param in (FWIParameter.FFMC, FWIParameter.FWI, FWIParameter.ISI)[:existing]
    }
    s3_client = MagicMock()
    s3_client.all_objects_exist = AsyncMock(side_effect=lambda *keys: set(keys) <= present)

    complete = await HOURLY_FWI_GRAPH.raster_keys_for(when, RunType.ACTUAL, addresser).is_complete(
        s3_client
    )

    assert complete is (existing == 3)


def test_a_forecasts_first_day_writes_forecasts_from_actual_seeds():
    when = datetime(2025, 7, 5, 20, tzinfo=timezone.utc)
    step = DAILY_FWI_GRAPH.raster_keys_for(
        when, RunType.FORECAST, SFMSNGRasterAddresser(), seed_run_type=RunType.ACTUAL
    )

    assert step.seed_keys()[FWIParameter.FFMC] == "sfms_ng/actual/2025/07/04/ffmc_20250704.tif"
    assert step.output_keys()[FWIParameter.FFMC] == "sfms_ng/forecast/2025/07/05/ffmc_20250705.tif"


def test_a_step_reads_seeds_of_its_own_run_type_by_default():
    step = DAILY_FWI_GRAPH.raster_keys_for(
        datetime(2025, 7, 5, 20, tzinfo=timezone.utc), RunType.ACTUAL, None
    )

    assert step.seed_run_type == RunType.ACTUAL
