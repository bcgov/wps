"""Tests for one day's SFMS run: each step is handed the outputs of the steps it reads."""

from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, call

import pytest
from pytest_mock import MockerFixture
from wps_shared.sfms.raster_addresser import FBPParameter

from wps_sfms.daily import DailySeedKeys, MissingSeedsError, require_seeds, run_daily
from wps_sfms.sfmsng_raster_addresser import SFMSNGRasterAddresser
from wps_sfms.steps.weather import WeatherKeys
from wps_sfms.tests.run_test_utils import a_run, station_weather

WEATHER = WeatherKeys("temperature", "rh", "wind_speed", "wind_direction", "precipitation")
PRIMARY_FBP = {FBPParameter.ROS: "ros"}

pytestmark = pytest.mark.usefixtures("some_bucket")


@pytest.fixture
def steps(mocker: MockerFixture) -> MagicMock:
    """Every step the daily run calls, each returning its raster's name as its key, attached to
    one parent mock so the order they're called in is recorded."""
    parent = MagicMock()

    def stub(name: str, return_value) -> AsyncMock:
        step = mocker.patch(f"wps_sfms.daily.{name}", new=AsyncMock(return_value=return_value))
        parent.attach_mock(step, name)
        return step

    stub("calculate_fmc", "fmc")
    stub("interpolate_weather", WEATHER)
    stub("interpolate_danger_rating", "danger_rating")
    for index in ("ffmc", "dmc", "dc"):
        stub(f"calculate_{index}", index)
        stub(f"interpolate_{index}_from_stations", f"{index}_from_stations")
    stub("calculate_isi", "isi")
    stub("calculate_bui", "bui")
    stub("calculate_fwi", "fwi")
    stub("resolve_temporal_fuel", "temporal_fuel")
    stub("calculate_primary_fbp", PRIMARY_FBP)
    stub("calculate_ignition_probability", "ignition_probability")
    return parent


def a_daily_run(*, seeds_exist: bool = True):
    s3_client = MagicMock()
    s3_client.put_object = AsyncMock()
    s3_client.all_objects_exist = AsyncMock(return_value=seeds_exist)
    return a_run(s3_client=s3_client, addresser=MagicMock(wraps=SFMSNGRasterAddresser()))


@pytest.mark.anyio
async def test_each_step_reads_the_outputs_of_the_steps_before_it(steps):
    run = a_daily_run()
    stations = station_weather()

    daily_raster_keys = await run_daily(
        run,
        stations,
        seeds=DailySeedKeys(ffmc="previous_ffmc", dmc="previous_dmc", dc="previous_dc"),
    )

    assert steps.mock_calls == [
        call.calculate_fmc(run),
        call.interpolate_weather(run, stations, steps.interpolate_weather.call_args.args[2]),
        call.interpolate_danger_rating(run, stations),
        call.calculate_ffmc(run, WEATHER, "previous_ffmc"),
        call.calculate_dmc(run, WEATHER, "previous_dmc"),
        call.calculate_dc(run, WEATHER, "previous_dc"),
        call.calculate_isi(run, "ffmc", "wind_speed"),
        call.calculate_bui(run, "dmc", "dc"),
        call.calculate_fwi(run, "isi", "bui"),
        call.resolve_temporal_fuel(run),
        call.calculate_primary_fbp(run, "temporal_fuel", "fmc", "ffmc", "bui", WEATHER),
        call.calculate_ignition_probability(
            run, "temporal_fuel", "ffmc", "dmc", "dc", "isi", "bui"
        ),
    ]
    assert daily_raster_keys.fwi == "fwi"
    assert daily_raster_keys.seeds_for_the_next_day() == DailySeedKeys(
        ffmc="ffmc", dmc="dmc", dc="dc"
    )
    assert daily_raster_keys.primary_fbp == PRIMARY_FBP
    # a run that succeeds writes its manifest once
    run.s3_client.put_object.assert_awaited_once()
    assert run.manifest.status == "success"


@pytest.mark.anyio
async def test_a_reset_interpolates_ffmc_dmc_and_dc_and_derives_the_rest_from_them(steps):
    run = a_daily_run()
    stations = station_weather()

    await run_daily(run, stations, seeds=None)

    steps.interpolate_ffmc_from_stations.assert_awaited_once_with(run, stations)
    steps.interpolate_dmc_from_stations.assert_awaited_once_with(run, stations)
    steps.interpolate_dc_from_stations.assert_awaited_once_with(run, stations)
    steps.calculate_ffmc.assert_not_awaited()
    steps.calculate_isi.assert_awaited_once_with(run, "ffmc_from_stations", "wind_speed")
    steps.calculate_bui.assert_awaited_once_with(run, "dmc_from_stations", "dc_from_stations")


@pytest.mark.anyio
async def test_missing_seeds_fail_the_run_after_the_rasters_that_need_none(steps):
    run = a_daily_run(seeds_exist=False)
    seeds = DailySeedKeys(ffmc="previous_ffmc", dmc="previous_dmc", dc="previous_dc")

    with pytest.raises(MissingSeedsError, match="ffmc=previous_ffmc"):
        await run_daily(run, station_weather(), seeds=seeds)

    steps.calculate_fmc.assert_awaited_once()
    steps.interpolate_weather.assert_awaited_once()
    steps.interpolate_danger_rating.assert_awaited_once()
    steps.calculate_ffmc.assert_not_awaited()
    run.s3_client.put_object.assert_awaited_once()
    assert run.manifest.failed_step == "daily_actuals"


@pytest.mark.anyio
async def test_a_reset_reads_no_seeds(steps):
    run = a_daily_run(seeds_exist=False)

    await run_daily(run, station_weather(), seeds=None)

    run.s3_client.all_objects_exist.assert_not_awaited()
    assert run.manifest.status == "success"


@pytest.mark.anyio
async def test_a_failed_step_stops_the_run_and_writes_its_manifest_with_the_failure(steps):
    steps.calculate_isi.side_effect = RuntimeError("isi failed")
    run = a_daily_run()

    with pytest.raises(RuntimeError, match="isi failed"):
        await run_daily(run, station_weather(), seeds=None)

    steps.calculate_bui.assert_not_awaited()
    run.s3_client.put_object.assert_awaited_once()
    assert run.manifest.status == "failed"
    # the step's own tracked job is recorded first when it has one; this stub has none
    assert run.manifest.failed_step == "daily_actuals"


@pytest.mark.anyio
async def test_require_seeds_names_every_missing_seed():
    s3_client = MagicMock()
    s3_client.all_objects_exist = AsyncMock(side_effect=lambda key: key == "ffmc.tif")
    seeds = DailySeedKeys(ffmc="ffmc.tif", dmc="dmc.tif", dc="dc.tif")

    with pytest.raises(MissingSeedsError, match="dmc=dmc.tif, dc=dc.tif"):
        await require_seeds(s3_client, seeds)


@pytest.mark.anyio
async def test_require_seeds_passes_when_every_seed_exists():
    s3_client = MagicMock()
    s3_client.all_objects_exist = AsyncMock(return_value=True)

    await require_seeds(s3_client, DailySeedKeys(ffmc="ffmc.tif", dmc="dmc.tif", dc="dc.tif"))


def test_a_days_seeds_are_the_actual_ffmc_dmc_and_dc_of_the_day_before():
    seeds = DailySeedKeys.from_actuals_before(
        SFMSNGRasterAddresser(), datetime(2025, 7, 4, 20, tzinfo=timezone.utc)
    )

    assert seeds == DailySeedKeys(
        ffmc="sfms_ng/actual/2025/07/03/ffmc_20250703.tif",
        dmc="sfms_ng/actual/2025/07/03/dmc_20250703.tif",
        dc="sfms_ng/actual/2025/07/03/dc_20250703.tif",
    )
