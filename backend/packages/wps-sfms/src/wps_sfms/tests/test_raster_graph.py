"""Tests for the SFMS raster graphs."""

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest
from pytest_mock import MockerFixture
from wps_shared.db.models.sfms_run import SFMSRunLogJobName
from wps_shared.run_type import RunType
from wps_shared.sfms.cadence import DAILY_CADENCE, HOURLY_CADENCE
from wps_shared.sfms.raster_addresser import (
    PRIMARY_FBP_PARAMETERS,
    FBPParameter,
    FWIParameter,
)
from wps_shared.sfms.raster_addresser import SFMSInterpolatedWeatherParameter as WeatherParameter

from wps_sfms.interpolation.field import build_ffmc_field
from wps_sfms.processors.fwi_calculators import (
    FFMCCalculator,
    FWIFinalCalculator,
    ISICalculator,
)
from wps_sfms.raster_graph import (
    Target,
    DAILY_GRAPH,
    HOURLY_GRAPH,
    SEED_CHECK_FAILURE,
    DerivedRaster,
    Raster,
    RasterGraph,
)
from wps_sfms.raster_graph import graphs
from wps_sfms.raster_graph.node import Node, Produced
from wps_sfms.raster_graph.target import output_key, seed_run_type
from wps_sfms.raster_graph.nodes import FWIEquation, StationReset, Weather
from wps_sfms.sfmsng_raster_addresser import SFMSNGRasterAddresser
from wps_sfms.tests.run_test_utils import FMC_KEY, WEATHER_KEYS, a_run, station_weather

FFMC_RESET = StationReset(SFMSRunLogJobName.FFMC_INTERPOLATION, build_ffmc_field)
HOURLY_WEATHER = Weather(interpolation_jobs=graphs.hourly_weather.interpolation_jobs)


def ffmc(**overrides) -> FWIEquation:
    """FFMC from ``HOURLY_WEATHER``, as the daily graph defines it, with any argument replaced."""
    arguments = {
        "previous_step_inputs": (FWIParameter.FFMC,),
        "same_step_inputs": HOURLY_WEATHER.outputs(
            WeatherParameter.TEMP,
            WeatherParameter.RH,
            WeatherParameter.WIND_SPEED,
            WeatherParameter.PRECIP,
        ),
        "station_reset": FFMC_RESET,
    } | overrides
    return FWIEquation(
        calculator=FFMCCalculator(), calculation_job=SFMSRunLogJobName.FFMC_CALCULATION, **arguments
    )


FFMC_NODE = ffmc()


def isi(**overrides) -> FWIEquation:
    """ISI from ``FFMC_NODE`` and ``HOURLY_WEATHER``, with any argument replaced."""
    arguments = {
        "same_step_inputs": (
            *FFMC_NODE.outputs(FWIParameter.FFMC),
            *HOURLY_WEATHER.outputs(WeatherParameter.WIND_SPEED),
        )
    } | overrides
    return FWIEquation(
        calculator=ISICalculator(), calculation_job=SFMSRunLogJobName.ISI_CALCULATION, **arguments
    )


def hourly_fwi(isi_node: FWIEquation) -> FWIEquation:
    return FWIEquation(
        calculator=FWIFinalCalculator(),
        calculation_job=SFMSRunLogJobName.HOURLY_FWI_CALCULATION,
        same_step_inputs=isi_node.outputs(FWIParameter.ISI),
        latest_daily_inputs=graphs.bui.outputs(FWIParameter.BUI),
    )


@dataclass(frozen=True, kw_only=True, eq=False)
class Stub(Node):
    """A node that writes ``stub_writes`` and produces nothing, to build graphs from."""

    stub_name: str
    stub_writes: tuple
    stub_job: SFMSRunLogJobName

    @property
    def name(self):
        return self.stub_name

    @property
    def writes(self):
        return self.stub_writes

    @property
    def job_names(self):
        return (self.stub_job,)

    async def produce(self, run_context, cadence, reads, station_weather) -> Produced:
        return Produced()


# the graphs


@pytest.mark.parametrize(
    "graph,expected_order",
    [
        (
            DAILY_GRAPH,
            [
                "fmc",
                "weather",
                "danger_rating",
                "ffmc",
                "dmc",
                "dc",
                "isi",
                "bui",
                "fwi",
                "temporal_fuel",
                "primary_fbp",
                "ignition_probability",
            ],
        ),
        (HOURLY_GRAPH, ["weather", "ffmc", "isi", "fwi"]),
    ],
    ids=["daily", "hourly"],
)
def test_nodes_run_in_the_order_of_the_fwi_system_then_fbp(graph, expected_order):
    assert [node.name for node in graph.nodes] == expected_order


@pytest.mark.parametrize("graph", [DAILY_GRAPH, HOURLY_GRAPH], ids=["daily", "hourly"])
def test_every_node_reading_its_previous_value_can_be_reset_from_stations(graph):
    assert all(
        node.can_reset_from_stations == bool(node.previous_step_inputs) for node in graph.nodes
    )


@pytest.mark.parametrize(
    "no_inputs",
    [graphs.fmc, graphs.weather, graphs.danger_rating, graphs.temporal_fuel],
    ids=lambda node: node.name,
)
def test_the_nodes_with_no_inputs_are_made_from_stations_and_static_rasters(no_inputs):

    assert no_inputs.same_step_inputs == ()
    assert no_inputs.previous_step_inputs == ()
    assert no_inputs.latest_daily_inputs == ()


# a node checks its inputs are ones it can have


@pytest.mark.parametrize(
    "equation,message",
    [
        (
            isi(same_step_inputs=FFMC_NODE.outputs(FWIParameter.FFMC)),
            "isi's same step and latest daily inputs are ffmc, not",
        ),
        (
            ffmc(
                previous_step_inputs=(),
                station_reset=None,
                latest_daily_inputs=FFMC_NODE.outputs(FWIParameter.FFMC),
            ),
            "ffmc's previous step inputs are , not its equation's: ffmc",
        ),
    ],
    ids=["missing an input", "a previous step input from another step"],
)
def test_an_equations_inputs_are_its_calculators(equation, message):
    with pytest.raises(ValueError, match=message):
        equation.check()


def test_an_input_is_a_raster_its_node_writes():
    with pytest.raises(ValueError, match="weather doesn't write ffmc"):
        HOURLY_WEATHER.outputs(FWIParameter.FFMC)


def test_each_same_step_input_names_the_node_it_comes_from():
    isi_node = graphs.isi

    assert [(i.node.name, i.raster) for i in isi_node.same_step_inputs] == [
        ("ffmc", FWIParameter.FFMC),
        ("weather", WeatherParameter.WIND_SPEED),
    ]


def test_a_node_can_only_read_its_own_previous_value():
    class ISIFromThePreviousFFMC(ISICalculator):
        previous_step_inputs = (FWIParameter.FFMC,)

    node = FWIEquation(
        calculator=ISIFromThePreviousFFMC(),
        calculation_job=SFMSRunLogJobName.ISI_CALCULATION,
        previous_step_inputs=(FWIParameter.FFMC,),
        same_step_inputs=(
            *FFMC_NODE.outputs(FWIParameter.FFMC),
            *HOURLY_WEATHER.outputs(WeatherParameter.WIND_SPEED),
        ),
    )

    with pytest.raises(ValueError, match="isi can only read its own previous value, not ffmc"):
        node.check()


def test_a_node_reading_its_previous_value_needs_a_station_reset():
    with pytest.raises(ValueError, match="ffmc reads its previous value but has no station reset"):
        ffmc(station_reset=None).check()


def test_only_a_node_reading_its_previous_value_has_a_station_reset():
    node = isi(station_reset=StationReset(SFMSRunLogJobName.DMC_INTERPOLATION, build_ffmc_field))

    with pytest.raises(ValueError, match="isi has a station reset but doesn't read its previous"):
        node.check()


def test_a_graph_checks_each_nodes_inputs():
    with pytest.raises(ValueError, match="ffmc reads its previous value but has no station reset"):
        RasterGraph(DAILY_CADENCE, (HOURLY_WEATHER, ffmc(station_reset=None)))


@pytest.mark.anyio
@pytest.mark.parametrize(
    "reset_from_stations,expected",
    [
        (False, ["ffmc=sfms_ng/actual/2025/07/03/ffmc_20250703.tif"]),
        (True, []),
    ],
    ids=["calculated forward", "reset from stations"],
)
async def test_a_node_reports_its_missing_seeds_but_not_its_previous_value_on_a_reset(
    reset_from_stations, expected
):
    s3_client = MagicMock()
    s3_client.all_objects_exist = AsyncMock(return_value=False)
    target = Target(
        datetime(2025, 7, 4, 20, tzinfo=timezone.utc),
        RunType.ACTUAL,
        reset_from_stations=reset_from_stations,
    )

    walked = DAILY_GRAPH.walk(target, SFMSNGRasterAddresser())
    ffmc = next(p for p in walked if p.node.name == "ffmc")

    missing = await ffmc.find_missing_seeds(s3_client)

    assert missing == expected


def test_a_node_reads_each_raster_from_one_step():
    # it's handed its inputs by raster alone, so the same raster from two steps would collide
    node = Stub(
        stub_name="stub",
        stub_writes=(FBPParameter.SFC,),
        stub_job=SFMSRunLogJobName.PRIMARY_FBP_CALCULATION,
        same_step_inputs=FFMC_NODE.outputs(FWIParameter.FFMC),
        latest_daily_inputs=graphs.ffmc.outputs(FWIParameter.FFMC),
    )

    with pytest.raises(ValueError, match="stub reads ffmc from two steps"):
        node.check(earlier=[FFMC_NODE], daily_nodes=DAILY_GRAPH.nodes)


# a graph checks how its nodes connect


def test_a_node_listed_before_its_inputs_are_produced_is_rejected():
    # FWI reads ISI, which is only calculated after it
    isi_node = isi()
    nodes = (HOURLY_WEATHER, FFMC_NODE, hourly_fwi(isi_node), isi_node)

    with pytest.raises(ValueError, match="fwi reads isi from isi, which isn't listed before it"):
        RasterGraph(HOURLY_CADENCE, nodes, daily_graph=DAILY_GRAPH)


def test_each_job_is_tracked_by_one_node():
    nodes = (
        HOURLY_WEATHER,
        FFMC_NODE,
        FWIEquation(
            calculator=ISICalculator(),
            calculation_job=SFMSRunLogJobName.FFMC_CALCULATION,
            same_step_inputs=(
                *FFMC_NODE.outputs(FWIParameter.FFMC),
                *HOURLY_WEATHER.outputs(WeatherParameter.WIND_SPEED),
            ),
        ),
    )

    with pytest.raises(ValueError, match="Each job is tracked by one node"):
        RasterGraph(DAILY_CADENCE, nodes)


def test_each_raster_has_one_node():
    a = Stub(
        stub_name="a",
        stub_writes=(DerivedRaster.FMC,),
        stub_job=SFMSRunLogJobName.FOLIAR_MOISTURE_CONTENT,
    )
    b = Stub(
        stub_name="b", stub_writes=(DerivedRaster.FMC,), stub_job=SFMSRunLogJobName.TEMPORAL_FUEL
    )

    with pytest.raises(ValueError, match="Each raster needs exactly one node"):
        RasterGraph(DAILY_CADENCE, (a, b))


def test_each_node_has_a_unique_name():
    a = Stub(
        stub_name="a",
        stub_writes=(DerivedRaster.FMC,),
        stub_job=SFMSRunLogJobName.FOLIAR_MOISTURE_CONTENT,
    )
    b = Stub(
        stub_name="a",
        stub_writes=(DerivedRaster.TEMPORAL_FUEL,),
        stub_job=SFMSRunLogJobName.TEMPORAL_FUEL,
    )

    with pytest.raises(ValueError, match="Each node needs a unique name"):
        RasterGraph(DAILY_CADENCE, (a, b))


@pytest.mark.parametrize(
    "daily_graph",
    [None, RasterGraph(DAILY_CADENCE, (HOURLY_WEATHER,))],
    ids=["no daily graph", "daily graph without bui"],
)
def test_a_latest_daily_input_is_from_a_node_of_the_daily_graph(daily_graph):
    isi_node = isi()
    nodes = (HOURLY_WEATHER, FFMC_NODE, isi_node, hourly_fwi(isi_node))

    with pytest.raises(
        ValueError, match="fwi reads the latest daily bui from bui, which isn't in the daily graph"
    ):
        RasterGraph(HOURLY_CADENCE, nodes, daily_graph=daily_graph)


# keys a step reads and writes


def walked_seed_keys(graph: RasterGraph, target: Target) -> dict:
    """The seeds every node of ``target``'s step of ``graph`` reads, as the walk plans them."""
    walked = graph.walk(target, SFMSNGRasterAddresser())
    return {raster: key for planned in walked for raster, key in planned.seed_keys.items()}


@pytest.mark.parametrize(
    "graph,when,expected",
    [
        (
            DAILY_GRAPH,
            datetime(2025, 7, 4, 20, tzinfo=timezone.utc),
            {
                FWIParameter.FFMC: "sfms_ng/actual/2025/07/03/ffmc_20250703.tif",
                FWIParameter.DMC: "sfms_ng/actual/2025/07/03/dmc_20250703.tif",
                FWIParameter.DC: "sfms_ng/actual/2025/07/03/dc_20250703.tif",
            },
        ),
        (
            HOURLY_GRAPH,
            datetime(2025, 7, 4, 21, tzinfo=timezone.utc),
            {
                FWIParameter.FFMC: "sfms_ng/actual/hourly/2025/07/04/20/ffmc_2025070420.tif",
                FWIParameter.BUI: "sfms_ng/actual/2025/07/04/bui_20250704.tif",
            },
        ),
        (
            HOURLY_GRAPH,
            datetime(2025, 7, 4, 0, tzinfo=timezone.utc),
            {
                FWIParameter.FFMC: "sfms_ng/actual/hourly/2025/07/03/23/ffmc_2025070323.tif",
                FWIParameter.BUI: "sfms_ng/actual/2025/07/03/bui_20250703.tif",
            },
        ),
        (
            HOURLY_GRAPH,
            datetime(2025, 7, 4, 20, tzinfo=timezone.utc),
            {
                FWIParameter.FFMC: "sfms_ng/actual/hourly/2025/07/04/19/ffmc_2025070419.tif",
                FWIParameter.BUI: "sfms_ng/actual/2025/07/04/bui_20250704.tif",
            },
        ),
    ],
    ids=["daily", "hourly after 20 UTC", "hourly at midnight", "hourly at 20 UTC"],
)
def test_the_seeds_are_the_fwi_codes_and_for_hourly_the_daily_bui(graph, when: datetime, expected):
    assert walked_seed_keys(graph, Target(when, RunType.ACTUAL)) == expected


@pytest.mark.anyio
@pytest.mark.parametrize("missing_param", [FWIParameter.FFMC, FWIParameter.DMC, FWIParameter.DC])
async def test_missing_seeds_are_only_the_ones_that_dont_exist(missing_param: FWIParameter):
    addresser = MagicMock()
    addresser.get_raster_key.side_effect = lambda dt, run_type, name, cadence: (
        f"{run_type.value}_{name}_{dt:%Y%m%d}.tif"
    )
    missing_key = f"actual_{missing_param.value}_20240703.tif"
    s3_client = MagicMock()
    s3_client.all_objects_exist = AsyncMock(side_effect=lambda key: key != missing_key)
    datetime_to_process = datetime(2024, 7, 4, 20, tzinfo=timezone.utc)

    walked = DAILY_GRAPH.walk(Target(datetime_to_process, RunType.ACTUAL), addresser)

    missing = [seed for planned in walked for seed in await planned.find_missing_seeds(s3_client)]

    assert missing == [f"{missing_param.value}={missing_key}"]


@pytest.mark.parametrize(
    "graph,hour,expected",
    [
        (DAILY_GRAPH, 20, {}),
        (HOURLY_GRAPH, 3, {FWIParameter.BUI: "sfms_ng/actual/2025/07/03/bui_20250703.tif"}),
        (HOURLY_GRAPH, 21, {FWIParameter.BUI: "sfms_ng/actual/2025/07/04/bui_20250704.tif"}),
    ],
    ids=["daily has none", "hourly before 20 UTC", "hourly after 20 UTC"],
)
def test_latest_daily_keys_are_todays_from_20_utc(graph, hour: int, expected):
    when = datetime(2025, 7, 4, hour, tzinfo=timezone.utc)

    walked = graph.walk(Target(when, RunType.ACTUAL), SFMSNGRasterAddresser())

    assert {
        raster: key for planned in walked for raster, key in planned.latest_daily_keys.items()
    } == expected


def test_a_forecasts_first_day_writes_forecasts_from_actual_seeds():
    target = Target(
        datetime(2025, 7, 5, 20, tzinfo=timezone.utc),
        RunType.FORECAST,
        seed_actual_date=date(2025, 7, 4),
    )

    seeds = walked_seed_keys(DAILY_GRAPH, target)

    assert seeds[FWIParameter.FFMC] == "sfms_ng/actual/2025/07/04/ffmc_20250704.tif"
    assert (
        output_key(DAILY_CADENCE, target, SFMSNGRasterAddresser(), FWIParameter.FFMC)
        == "sfms_ng/forecast/2025/07/05/ffmc_20250705.tif"
    )


@pytest.mark.parametrize(
    "run_type,seed_actual_date,expected",
    [
        (RunType.ACTUAL, None, RunType.ACTUAL),
        (RunType.FORECAST, date(2025, 7, 4), RunType.ACTUAL),
        (RunType.FORECAST, date(2025, 7, 3), RunType.FORECAST),
        (RunType.FORECAST, None, RunType.FORECAST),
    ],
    ids=["an actual", "a forecast's first day", "a later forecast day", "a forecast"],
)
def test_only_an_actual_or_a_forecasts_first_day_seeds_from_actuals(
    run_type, seed_actual_date, expected
):
    target = Target(
        datetime(2025, 7, 5, 20, tzinfo=timezone.utc), run_type, seed_actual_date=seed_actual_date
    )

    assert seed_run_type(DAILY_CADENCE, target) == expected


# running a graph's FWI

# manifest keys strip this bucket's GDAL prefix
pytestmark = pytest.mark.usefixtures("some_bucket")

# the daily graph's FWI, from its weather
DAILY_FWI = RasterGraph(
    DAILY_CADENCE,
    tuple(
        node
        for node in DAILY_GRAPH.nodes
        if node.name in ("weather", "ffmc", "dmc", "dc", "isi", "bui", "fwi")
    ),
)
GDAL = "/vsis3/some bucket/"


def today(raster: Raster) -> str:
    """The key of ``raster`` the daily actual step on 2025-07-04 writes."""
    return f"sfms_ng/actual/2025/07/04/{raster.value}_20250704.tif"


def stub_addresser(addresser: MagicMock) -> None:
    """Give an addresser realistic raster keys and FWI inputs."""
    real = SFMSNGRasterAddresser()
    addresser.get_raster_key.side_effect = real.get_raster_key
    addresser.get_index_key.side_effect = real.get_index_key
    # the keys the plan names for the rest of the daily graph's rasters
    addresser.get_weather_key.side_effect = real.get_weather_key
    addresser.get_fbp_key.side_effect = real.get_fbp_key
    addresser.get_danger_rating_key.side_effect = real.get_danger_rating_key
    addresser.get_fmc_key.side_effect = real.get_fmc_key
    addresser.gdal_path.side_effect = lambda key: f"{GDAL}{key}"
    addresser.get_mask_key.return_value = f"{GDAL}sfms/static/bc_mask.tif"
    addresser.get_run_manifest_key.side_effect = real.get_run_manifest_key
    # the static rasters a run that calculates FMC records
    addresser.get_elevation_key.side_effect = real.get_elevation_key
    addresser.get_latitude_key.side_effect = real.get_latitude_key
    addresser.get_longitude_key.side_effect = real.get_longitude_key


@pytest.fixture
def fwi_processor(mocker: MockerFixture) -> MagicMock:
    processor = MagicMock()
    processor.calculate_index = AsyncMock()
    mocker.patch("wps_sfms.raster_graph.nodes.fwi.FWIProcessor", return_value=processor)
    return processor


@pytest.fixture
def interpolator(mocker: MockerFixture) -> MagicMock:
    interpolator = mocker.patch("wps_sfms.raster_graph.nodes.fwi.Interpolator").return_value
    interpolator.process = AsyncMock()
    return interpolator


def a_graph_run(*, exists=True, **kwargs):
    """A run with a stubbed addresser. Its S3 client says every key exists, unless ``exists``
    says otherwise."""
    addresser = MagicMock()
    stub_addresser(addresser)
    s3_client = MagicMock()
    s3_client.all_objects_exist = AsyncMock(
        side_effect=exists if callable(exists) else lambda *_keys: exists
    )
    # executing a run writes its manifest
    s3_client.put_object = AsyncMock()
    return a_run(addresser=addresser, s3_client=s3_client, **kwargs)


async def plan_and_execute(graph, run, stations, provided=None):
    """Plan a run's target against its stubbed S3 client, then execute the plan."""
    plan = await graph.plan(run.target, run.raster_addresser, run.s3_client, provided=provided)
    return plan, await graph.execute(run, plan, stations)


def index_keys_read(fwi_processor: MagicMock) -> list[dict]:
    return [call.args[3].index_keys for call in fwi_processor.calculate_index.await_args_list]


@pytest.mark.anyio
async def test_daily_fwi_records_seed_rasters_and_outputs(fwi_processor, tracked_jobs):
    run = a_graph_run()

    plan, result = await plan_and_execute(DAILY_FWI, run, station_weather(), provided=WEATHER_KEYS)

    assert result.keys_of(FWIParameter) == {param: today(param) for param in FWIParameter}
    assert plan.missing_seeds == ()
    # ISI reads the FFMC this step just calculated, so it isn't a seed
    assert index_keys_read(fwi_processor)[3] == {FWIParameter.FFMC: GDAL + today(FWIParameter.FFMC)}
    assert run.manifest.input.seed_rasters == {
        "ffmc": "sfms_ng/actual/2025/07/03/ffmc_20250703.tif",
        "dmc": "sfms_ng/actual/2025/07/03/dmc_20250703.tif",
        "dc": "sfms_ng/actual/2025/07/03/dc_20250703.tif",
    }
    assert run.manifest.output.fwi == {param.value: today(param) for param in FWIParameter}
    # the weather was provided, so only the equations ran
    assert tracked_jobs == [
        SFMSRunLogJobName.FFMC_CALCULATION,
        SFMSRunLogJobName.DMC_CALCULATION,
        SFMSRunLogJobName.DC_CALCULATION,
        SFMSRunLogJobName.ISI_CALCULATION,
        SFMSRunLogJobName.BUI_CALCULATION,
        SFMSRunLogJobName.FWI_CALCULATION,
    ]


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("seed_actual_date", "seed_run_type"),
    [(date(2025, 7, 3), "actual"), (date(2025, 7, 2), "forecast")],
    ids=["day after the latest actual", "later forecast day"],
)
async def test_forecast_seeds_from_the_latest_actual_then_from_forecasts(
    fwi_processor, tracked_jobs, seed_actual_date: date, seed_run_type: str
):
    run = a_graph_run(run_type=RunType.FORECAST, seed_actual_date=seed_actual_date)

    await plan_and_execute(DAILY_FWI, run, station_weather(), provided=WEATHER_KEYS)

    assert run.manifest.input.seed_rasters == {
        param: f"sfms_ng/{seed_run_type}/2025/07/03/{param}_20250703.tif"
        for param in ("ffmc", "dmc", "dc")
    }


@pytest.mark.anyio
async def test_daily_fwi_is_skipped_when_seeds_are_missing(fwi_processor):
    run = a_graph_run(exists=False)

    plan, result = await plan_and_execute(DAILY_FWI, run, station_weather(), provided=WEATHER_KEYS)

    assert len(plan.missing_seeds) == 3
    assert plan.skipped_nodes == ("ffmc", "dmc", "dc", "isi", "bui", "fwi")
    assert result.keys_of(FWIParameter) == {}
    fwi_processor.calculate_index.assert_not_awaited()
    assert run.manifest.input.seed_rasters == {}
    assert run.manifest.output.fwi == {}
    assert run.manifest.failed_step == SEED_CHECK_FAILURE


@pytest.mark.anyio
async def test_a_daily_reset_derives_isi_bui_and_fwi_from_the_interpolated_codes(
    fwi_processor, interpolator, tracked_jobs
):
    # a reset reads no seeds, so it doesn't matter that they're missing
    run = a_graph_run(reset_from_stations=True, exists=False)

    plan, result = await plan_and_execute(DAILY_FWI, run, station_weather(), provided=WEATHER_KEYS)

    assert result.keys_of(FWIParameter) == {param: today(param) for param in FWIParameter}
    # FFMC, DMC and DC are reset from station weather, then ISI, BUI and FWI derive from them
    assert tracked_jobs == [
        SFMSRunLogJobName.FFMC_INTERPOLATION,
        SFMSRunLogJobName.DMC_INTERPOLATION,
        SFMSRunLogJobName.DC_INTERPOLATION,
        SFMSRunLogJobName.ISI_CALCULATION,
        SFMSRunLogJobName.BUI_CALCULATION,
        SFMSRunLogJobName.FWI_CALCULATION,
    ]
    assert index_keys_read(fwi_processor) == [
        {FWIParameter.FFMC: GDAL + today(FWIParameter.FFMC)},
        {
            FWIParameter.DMC: GDAL + today(FWIParameter.DMC),
            FWIParameter.DC: GDAL + today(FWIParameter.DC),
        },
        {
            FWIParameter.ISI: GDAL + today(FWIParameter.ISI),
            FWIParameter.BUI: GDAL + today(FWIParameter.BUI),
        },
    ]
    assert run.manifest.input.seed_rasters == {}
    assert run.manifest.input.static_rasters == {"mask": "sfms/static/bc_mask.tif"}
    assert run.manifest.output.fwi == {param.value: today(param) for param in FWIParameter}
    assert run.manifest.failed_step is None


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
    fwi_processor, tracked_jobs, hour: int, previous_hour: str, daily_bui: str
):
    when = datetime(2025, 7, 4, hour, tzinfo=timezone.utc)
    run = a_graph_run(hour=hour, seed_actual_date=(when - timedelta(hours=1)).date())

    plan, result = await plan_and_execute(
        HOURLY_GRAPH, run, station_weather(), provided=WEATHER_KEYS
    )

    def this_hour(param: FWIParameter) -> str:
        return f"sfms_ng/actual/hourly/2025/07/04/{hour:02d}/{param.value}_20250704{hour:02d}.tif"

    assert run.manifest.input.seed_rasters == {
        "ffmc": f"sfms_ng/actual/{previous_hour}.tif",
        "bui": f"sfms_ng/actual/{daily_bui}.tif",
    }
    assert tracked_jobs == [
        SFMSRunLogJobName.HOURLY_FFMC_CALCULATION,
        SFMSRunLogJobName.HOURLY_ISI_CALCULATION,
        SFMSRunLogJobName.HOURLY_FWI_CALCULATION,
    ]
    assert index_keys_read(fwi_processor) == [
        {FWIParameter.FFMC: f"{GDAL}sfms_ng/actual/{previous_hour}.tif"},
        {FWIParameter.FFMC: GDAL + this_hour(FWIParameter.FFMC)},
        {
            FWIParameter.ISI: GDAL + this_hour(FWIParameter.ISI),
            FWIParameter.BUI: f"{GDAL}sfms_ng/actual/{daily_bui}.tif",
        },
    ]
    assert result.keys_of(FWIParameter) == {
        param: this_hour(param) for param in (FWIParameter.FFMC, FWIParameter.ISI, FWIParameter.FWI)
    }


@pytest.mark.anyio
async def test_only_hourly_fwi_is_skipped_when_the_daily_bui_is_missing(
    fwi_processor, tracked_jobs
):
    run = a_graph_run(
        exists=lambda key: "bui" not in key,
        hour=21,
        seed_actual_date=date(2025, 7, 4),
    )

    plan, result = await plan_and_execute(
        HOURLY_GRAPH, run, station_weather(), provided=WEATHER_KEYS
    )

    assert plan.missing_seeds == ("bui=sfms_ng/actual/2025/07/04/bui_20250704.tif",)
    # FFMC and ISI don't read the daily BUI, so they're still calculated
    assert plan.skipped_nodes == ("fwi",)
    assert tracked_jobs == [
        SFMSRunLogJobName.HOURLY_FFMC_CALCULATION,
        SFMSRunLogJobName.HOURLY_ISI_CALCULATION,
    ]
    assert run.manifest.failed_step == SEED_CHECK_FAILURE


@pytest.mark.anyio
async def test_an_hourly_reset_resets_ffmc_from_stations_and_reads_the_daily_bui(
    fwi_processor, interpolator, tracked_jobs
):
    run = a_graph_run(reset_from_stations=True, hour=3, seed_actual_date=date(2025, 7, 4))

    plan, result = await plan_and_execute(
        HOURLY_GRAPH, run, station_weather(), provided=WEATHER_KEYS
    )

    def this_hour(param: FWIParameter) -> str:
        return f"sfms_ng/actual/hourly/2025/07/04/03/{param.value}_2025070403.tif"

    assert tracked_jobs == [
        SFMSRunLogJobName.HOURLY_FFMC_INTERPOLATION,
        SFMSRunLogJobName.HOURLY_ISI_CALCULATION,
        SFMSRunLogJobName.HOURLY_FWI_CALCULATION,
    ]
    # FFMC is reset from the stations, so the daily BUI is the only seed
    daily_bui = "sfms_ng/actual/2025/07/03/bui_20250703.tif"
    assert run.manifest.input.seed_rasters == {"bui": daily_bui}
    assert index_keys_read(fwi_processor) == [
        {FWIParameter.FFMC: GDAL + this_hour(FWIParameter.FFMC)},
        {FWIParameter.ISI: GDAL + this_hour(FWIParameter.ISI), FWIParameter.BUI: GDAL + daily_bui},
    ]
    assert result.keys_of(FWIParameter) == {
        param: this_hour(param) for param in (FWIParameter.FFMC, FWIParameter.ISI, FWIParameter.FWI)
    }


@pytest.mark.anyio
async def test_an_hourly_reset_still_resets_ffmc_when_the_daily_bui_is_missing(
    fwi_processor, interpolator, tracked_jobs
):
    run = a_graph_run(
        reset_from_stations=True, exists=False, hour=3, seed_actual_date=date(2025, 7, 4)
    )

    plan, result = await plan_and_execute(
        HOURLY_GRAPH, run, station_weather(), provided=WEATHER_KEYS
    )

    assert plan.missing_seeds == ("bui=sfms_ng/actual/2025/07/03/bui_20250703.tif",)
    assert plan.skipped_nodes == ("fwi",)
    assert tracked_jobs == [
        SFMSRunLogJobName.HOURLY_FFMC_INTERPOLATION,
        SFMSRunLogJobName.HOURLY_ISI_CALCULATION,
    ]
    assert run.manifest.failed_step == SEED_CHECK_FAILURE


# running the whole daily graph


@pytest.fixture
def daily_steps(mocker: MockerFixture, fwi_processor, tracked_jobs) -> dict[str, AsyncMock]:
    """What every daily node calls to produce its rasters, stubbed to return the keys it would."""
    nodes = "wps_sfms.raster_graph.nodes"
    fbp_keys = {
        param: f"sfms_ng/actual/2025/07/04/{param.value}_20250704.tif"
        for param in PRIMARY_FBP_PARAMETERS
    }
    return {
        "fmc": mocker.patch(
            f"{nodes}.fmc.calculate_fmc",
            AsyncMock(return_value=Produced(written={DerivedRaster.FMC: FMC_KEY})),
        ),
        "weather": mocker.patch(
            f"{nodes}.weather.interpolate_weather", AsyncMock(return_value=WEATHER_KEYS)
        ),
        "danger_rating": mocker.patch(
            f"{nodes}.danger_rating.interpolate_danger_rating", AsyncMock(return_value="danger.tif")
        ),
        "temporal_fuel": mocker.patch(
            f"{nodes}.temporal_fuel.resolve_temporal_fuel",
            AsyncMock(
                return_value=Produced(written={DerivedRaster.TEMPORAL_FUEL: "fuel/2025-07-04.tif"})
            ),
        ),
        "primary_fbp": mocker.patch(
            f"{nodes}.fbp.calculate_primary_fbp", AsyncMock(return_value=fbp_keys)
        ),
        "ignition_probability": mocker.patch(
            f"{nodes}.ignition_probability.calculate_ignition_probability",
            AsyncMock(
                return_value={
                    FBPParameter.IGNITION_PROBABILITY: (
                        "sfms_ng/actual/2025/07/04/ignition_probability_20250704.tif"
                    )
                }
            ),
        ),
    }


@pytest.mark.anyio
async def test_the_daily_graph_feeds_fbp_this_steps_fuel_fmc_wind_ffmc_and_bui(daily_steps):
    run = a_graph_run()
    stations = station_weather()

    plan, result = await plan_and_execute(DAILY_GRAPH, run, stations)

    # each node is handed the keys the plan named for what it writes
    weather_run, weather_stations, weather_writes, weather_jobs = daily_steps[
        "weather"
    ].await_args.args
    assert (weather_run, weather_stations) == (run, stations)
    assert set(weather_writes) == set(WeatherParameter)
    assert weather_jobs == graphs.weather.interpolation_jobs
    daily_steps["danger_rating"].assert_awaited_once_with(
        run, stations, "sfms_ng/actual/2025/07/04/danger_rating_20250704.tif"
    )
    # FBP is handed only the rasters it reads, at the keys they were produced at
    _, fbp_reads, fbp_writes = daily_steps["primary_fbp"].await_args.args
    assert set(fbp_writes) == set(PRIMARY_FBP_PARAMETERS)
    assert fbp_reads[DerivedRaster.TEMPORAL_FUEL] == f"{GDAL}fuel/2025-07-04.tif"
    assert fbp_reads[DerivedRaster.FMC] == GDAL + FMC_KEY
    assert set(fbp_reads) == {
        DerivedRaster.TEMPORAL_FUEL,
        DerivedRaster.FMC,
        WeatherParameter.WIND_SPEED,
        WeatherParameter.WIND_DIRECTION,
        FWIParameter.FFMC,
        FWIParameter.BUI,
    }
    # ignition probability reads the fuel and every index but FWI
    _, ignition_reads, ignition_writes = daily_steps["ignition_probability"].await_args.args
    assert ignition_writes == {
        FBPParameter.IGNITION_PROBABILITY: (
            "sfms_ng/actual/2025/07/04/ignition_probability_20250704.tif"
        )
    }
    assert ignition_reads[DerivedRaster.TEMPORAL_FUEL] == f"{GDAL}fuel/2025-07-04.tif"
    assert set(ignition_reads) == {DerivedRaster.TEMPORAL_FUEL} | (
        set(FWIParameter) - {FWIParameter.FWI}
    )
    assert result.keys[DerivedRaster.DANGER_RATING] == "danger.tif"
    assert set(result.keys_of(FBPParameter)) == set(FBPParameter)
    assert plan.skipped_nodes == ()


@pytest.mark.anyio
async def test_missing_seeds_skip_fwi_and_fbp_but_not_the_nodes_with_no_inputs(daily_steps):
    run = a_graph_run(exists=False)

    plan, result = await plan_and_execute(DAILY_GRAPH, run, station_weather())

    assert plan.skipped_nodes == (
        "ffmc",
        "dmc",
        "dc",
        "isi",
        "bui",
        "fwi",
        "primary_fbp",
        "ignition_probability",
    )
    # the nodes with no inputs don't depend on any seed
    for step in ("fmc", "weather", "danger_rating", "temporal_fuel"):
        daily_steps[step].assert_awaited_once()
    daily_steps["primary_fbp"].assert_not_awaited()
    daily_steps["ignition_probability"].assert_not_awaited()


@pytest.mark.anyio
async def test_a_missing_seed_skips_only_the_nodes_that_depend_on_it(daily_steps, tracked_jobs):
    run = a_graph_run(exists=lambda key: "ffmc" not in key)

    plan, result = await plan_and_execute(DAILY_GRAPH, run, station_weather())

    assert plan.missing_seeds == ("ffmc=sfms_ng/actual/2025/07/03/ffmc_20250703.tif",)
    # ISI and FWI read FFMC, FBP reads FFMC and BUI, and ignition probability reads both
    assert plan.skipped_nodes == ("ffmc", "isi", "fwi", "primary_fbp", "ignition_probability")
    assert set(result.keys_of(FWIParameter)) == {
        FWIParameter.DMC,
        FWIParameter.DC,
        FWIParameter.BUI,
    }
    assert run.manifest.failed_step == SEED_CHECK_FAILURE


@pytest.mark.anyio
async def test_a_plan_decides_what_runs_before_anything_runs(daily_steps):
    run = a_graph_run(exists=lambda key: "ffmc" not in key)

    plan = await DAILY_GRAPH.plan(run.target, run.raster_addresser, run.s3_client)

    assert [planned.node.name for planned in plan.runnable] == [
        "fmc",
        "weather",
        "danger_rating",
        "dmc",
        "dc",
        "bui",
        "temporal_fuel",
    ]
    assert plan.skipped_nodes == ("ffmc", "isi", "fwi", "primary_fbp", "ignition_probability")
    for step in daily_steps.values():
        step.assert_not_awaited()


@pytest.mark.anyio
async def test_a_failing_node_is_the_runs_failure_even_when_seeds_are_missing(daily_steps):
    # missing seeds are recorded once every node has run, so a node's failure stays the cause
    error = RuntimeError("danger rating failed")

    async def fail(run_context, _stations, _output_key):
        run_context.manifest.record_failure("danger_rating", error)
        raise error

    daily_steps["danger_rating"].side_effect = fail
    run = a_graph_run(exists=False)

    with pytest.raises(RuntimeError, match="danger rating failed"):
        await plan_and_execute(DAILY_GRAPH, run, station_weather())

    assert run.manifest.failed_step == "danger_rating"


@pytest.mark.anyio
async def test_a_run_writes_its_manifest_to_the_daily_folder(daily_steps):
    run = a_graph_run()

    await plan_and_execute(DAILY_GRAPH, run, station_weather())

    key = run.s3_client.put_object.await_args.kwargs["key"]
    assert key.startswith("sfms_ng/runs/actual/2025/07/04/")
    assert run.manifest.status == "success"


@pytest.mark.anyio
async def test_an_hourly_run_writes_its_manifest_to_the_hourly_folder(fwi_processor, tracked_jobs):
    run = a_graph_run(hour=21, seed_actual_date=date(2025, 7, 4))

    await plan_and_execute(HOURLY_GRAPH, run, station_weather(), provided=WEATHER_KEYS)

    key = run.s3_client.put_object.await_args.kwargs["key"]
    assert key.startswith("sfms_ng/runs/actual/hourly/2025/07/04/")


@pytest.mark.anyio
async def test_a_failed_run_writes_its_manifest_with_the_failure_under_the_runs_name(daily_steps):
    daily_steps["weather"].side_effect = RuntimeError("weather failed")
    run = a_graph_run()

    with pytest.raises(RuntimeError, match="weather failed"):
        await plan_and_execute(DAILY_GRAPH, run, station_weather())

    run.s3_client.put_object.assert_awaited_once()
    assert run.manifest.status == "failed"
    assert run.manifest.failed_step == "daily_actuals"


@pytest.mark.anyio
async def test_a_danger_rating_with_no_stations_doesnt_stop_the_rest(daily_steps):
    daily_steps["danger_rating"].return_value = None
    run = a_graph_run()

    plan, result = await plan_and_execute(DAILY_GRAPH, run, station_weather())

    assert DerivedRaster.DANGER_RATING not in result.keys
    daily_steps["primary_fbp"].assert_awaited_once()


@pytest.mark.anyio
async def test_a_node_whose_rasters_are_provided_isnt_run(daily_steps):
    run = a_graph_run()

    plan, result = await plan_and_execute(
        DAILY_GRAPH, run, station_weather(), provided=WEATHER_KEYS
    )

    daily_steps["weather"].assert_not_awaited()
    assert result.keys_of(WeatherParameter) == WEATHER_KEYS
