"""Tests for the SFMS hourly actuals job."""

import json
import os
import sys
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest
from pytest_mock import MockerFixture
from wps_sfms.raster_graph import HOURLY_GRAPH, GraphResult, RasterGraph, Target
from wps_sfms.sfmsng_raster_addresser import SFMSNGRasterAddresser
from wps_sfms.tests.run_test_utils import WEATHER_KEYS
from wps_shared.db.models.sfms_run import SFMSRunLogJobName
from wps_shared.run_type import RunType
from wps_shared.sfms.cadence import DAILY_CADENCE, HOURLY_CADENCE
from wps_shared.sfms.raster_addresser import FWIParameter, SFMSInterpolatedWeatherParameter

from app.jobs import sfms_hourly_actuals
from app.jobs.sfms_hourly_actuals import (
    LOOKBACK_HOURS,
    existing_keys,
    hours_to_calculate,
    lookback,
    run_sfms_hourly_actual,
    run_sfms_hourly_actuals,
)

MODULE = "app.jobs.sfms_hourly_actuals"
CURRENT_HOUR = datetime(2025, 7, 4, 21, tzinfo=timezone.utc)
FWI_KEYS = {FWIParameter.FFMC: "ffmc.tif"}


def s3_with_complete_hours(
    complete_hours: set[datetime],
    weather_only: frozenset[datetime] = frozenset(),
    daily_bui: bool = True,
    without_fwi: frozenset[datetime] = frozenset(),
) -> MagicMock:
    """
    An S3 client where only the given hours have their weather and hourly indices, the
    ``weather_only`` hours just their weather, the ``without_fwi`` hours all but their FWI, as
    in winter, and every daily BUI exists unless ``daily_bui`` is False.
    """
    addresser = SFMSNGRasterAddresser()
    existing = {
        addresser.get_weather_key(hour, param, RunType.ACTUAL, HOURLY_CADENCE)
        for hour in complete_hours | weather_only | without_fwi
        for param in SFMSInterpolatedWeatherParameter
    }
    existing |= {
        addresser.get_index_key(hour, param, RunType.ACTUAL, HOURLY_CADENCE)
        for hour in without_fwi
        for param in (FWIParameter.FFMC, FWIParameter.ISI)
    }
    existing |= {
        addresser.get_index_key(hour, param, RunType.ACTUAL, HOURLY_CADENCE)
        for hour in complete_hours
        for param in (FWIParameter.FFMC, FWIParameter.ISI, FWIParameter.FWI)
    }
    if daily_bui:
        existing |= {
            addresser.get_index_key(
                DAILY_CADENCE.step_for(date(2025, 7, day)), FWIParameter.BUI, RunType.ACTUAL
            )
            for day in range(1, 6)
        }
    s3_client = MagicMock()
    s3_client.all_objects_exist = AsyncMock(side_effect=lambda *keys: set(keys) <= existing)

    async def iter_keys(prefix: str):
        for key in sorted(existing):
            if key.startswith(prefix):
                yield key

    s3_client.iter_keys = MagicMock(side_effect=iter_keys)
    return s3_client


async def scan(s3_client: MagicMock) -> list[datetime]:
    """The hours a run at ``CURRENT_HOUR`` calculates, from one listing of what exists."""
    addresser = SFMSNGRasterAddresser()
    hours = lookback(CURRENT_HOUR)
    return hours_to_calculate(hours, await existing_keys(hours, addresser, s3_client), addresser)


def hours_before(hour: datetime, count: int) -> set[datetime]:
    return {hour - HOURLY_CADENCE.step * back for back in range(1, count + 1)}


@pytest.mark.anyio
async def test_nothing_to_calculate_when_every_hour_in_the_lookback_is_complete():
    s3_client = s3_with_complete_hours(hours_before(CURRENT_HOUR, LOOKBACK_HOURS) | {CURRENT_HOUR})

    assert await scan(s3_client) == []


@pytest.mark.anyio
async def test_calculates_from_the_earliest_incomplete_hour_up_to_the_current_one():
    earliest_missing = CURRENT_HOUR - timedelta(hours=5)
    # an hour after the gap is complete, but is recalculated from the gap's new FFMC
    complete = hours_before(earliest_missing, 60) | {CURRENT_HOUR - timedelta(hours=2)}
    s3_client = s3_with_complete_hours(complete)

    hours = await scan(s3_client)

    assert hours == [earliest_missing + HOURLY_CADENCE.step * step for step in range(6)]


@pytest.mark.anyio
async def test_lists_each_day_once_instead_of_checking_each_raster():
    s3_client = s3_with_complete_hours(hours_before(CURRENT_HOUR, LOOKBACK_HOURS) | {CURRENT_HOUR})

    await scan(s3_client)

    # the 48 hours up to 21:00 on July 4 span July 2 to 4, and read the daily BUI of each
    assert [call.args[0] for call in s3_client.iter_keys.call_args_list] == [
        "sfms_ng/actual/hourly/2025/07/02/",
        "sfms_ng/actual/hourly/2025/07/03/",
        "sfms_ng/actual/hourly/2025/07/04/",
        "sfms_ng/actual/2025/07/02/",
        "sfms_ng/actual/2025/07/03/",
        "sfms_ng/actual/2025/07/04/",
    ]
    s3_client.all_objects_exist.assert_not_called()


@pytest.mark.anyio
async def test_finds_a_gap_in_the_middle_of_the_lookback():
    gap = CURRENT_HOUR - timedelta(hours=30)
    complete = (hours_before(CURRENT_HOUR, 60) | {CURRENT_HOUR}) - {gap}
    s3_client = s3_with_complete_hours(complete)

    hours = await scan(s3_client)

    assert hours[0] == gap
    assert hours[-1] == CURRENT_HOUR


@pytest.mark.anyio
async def test_looks_back_no_further_than_the_lookback():
    s3_client = s3_with_complete_hours(set())

    hours = await scan(s3_client)

    assert len(hours) == LOOKBACK_HOURS
    assert hours[0] == CURRENT_HOUR - HOURLY_CADENCE.step * (LOOKBACK_HOURS - 1)
    assert hours[-1] == CURRENT_HOUR


@pytest.fixture
def job(mocker: MockerFixture, monkeypatch):
    """The job's external dependencies, with each hour's run mocked."""
    monkeypatch.setenv("OBJECT_STORE_BUCKET", "test-bucket")

    @asynccontextmanager
    async def _session_scope():
        yield MagicMock()

    mocker.patch(f"{MODULE}.get_async_read_session_scope", _session_scope)
    mocker.patch(
        f"{MODULE}.get_fuel_type_raster_by_year",
        new_callable=AsyncMock,
        return_value=MagicMock(year=2025, object_store_path="sfms/fuel/2025/fuel.tif"),
    )
    client_session = MagicMock()
    client_session.__aenter__ = AsyncMock(return_value=client_session)
    client_session.__aexit__ = AsyncMock(return_value=None)
    mocker.patch(f"{MODULE}.ClientSession", return_value=client_session)
    mocker.patch(f"{MODULE}.WfwxApi")
    return mocker.patch(
        f"{MODULE}.run_sfms_hourly_actual", new_callable=AsyncMock, return_value=FWI_KEYS
    )


def use_s3(mocker: MockerFixture, s3_client: MagicMock) -> None:
    s3_client.__aenter__ = AsyncMock(return_value=s3_client)
    s3_client.__aexit__ = AsyncMock(return_value=None)
    mocker.patch(f"{MODULE}.S3Client", return_value=s3_client)


def runs(run_hour: AsyncMock) -> list[tuple[datetime, bool]]:
    return [(call.args[0], call.kwargs["reset_from_stations"]) for call in run_hour.await_args_list]


@pytest.mark.anyio
async def test_calculates_forward_from_the_hour_before_the_gap(mocker: MockerFixture, job):
    use_s3(mocker, s3_with_complete_hours(hours_before(CURRENT_HOUR - timedelta(hours=1), 60)))

    await run_sfms_hourly_actuals(CURRENT_HOUR)

    assert runs(job) == [(CURRENT_HOUR - timedelta(hours=1), False), (CURRENT_HOUR, False)]


@pytest.mark.anyio
async def test_resets_ffmc_from_stations_when_no_hour_before_the_gap_is_complete(
    mocker: MockerFixture, job
):
    use_s3(mocker, s3_with_complete_hours(set()))

    await run_sfms_hourly_actuals(CURRENT_HOUR)

    # only the first hour resets: the rest calculate forward from the hour before
    assert [reset for _, reset in runs(job)] == [True] + [False] * (LOOKBACK_HOURS - 1)


@pytest.mark.anyio
async def test_resets_ffmc_after_an_hour_that_produced_none(mocker: MockerFixture, job):
    use_s3(mocker, s3_with_complete_hours(hours_before(CURRENT_HOUR - timedelta(hours=2), 60)))
    job.side_effect = [FWI_KEYS, {}, FWI_KEYS]

    await run_sfms_hourly_actuals(CURRENT_HOUR)

    # the hour after it has no FFMC to calculate forward from, so it resets from stations
    assert runs(job) == [
        (CURRENT_HOUR - timedelta(hours=2), False),
        (CURRENT_HOUR - timedelta(hours=1), False),
        (CURRENT_HOUR, True),
    ]


@pytest.mark.anyio
async def test_calculates_forward_from_an_earlier_runs_ffmc_without_its_fwi(
    mocker: MockerFixture, job
):
    without_fwi = CURRENT_HOUR - timedelta(hours=1)
    use_s3(
        mocker,
        s3_with_complete_hours(
            hours_before(without_fwi, 60), daily_bui=False, without_fwi=frozenset({without_fwi})
        ),
    )
    # the hour without its FWI starts no run, since it can't calculate FWI without the BUI
    job.side_effect = [{}, FWI_KEYS]

    await run_sfms_hourly_actuals(CURRENT_HOUR)

    assert runs(job) == [(without_fwi, False), (CURRENT_HOUR, False)]


@pytest.mark.anyio
async def test_hands_each_hour_what_exists(mocker: MockerFixture, job):
    s3_client = s3_with_complete_hours(hours_before(CURRENT_HOUR, 60))
    use_s3(mocker, s3_client)

    await run_sfms_hourly_actuals(CURRENT_HOUR)

    daily_bui = "sfms_ng/actual/2025/07/04/bui_20250704.tif"
    assert daily_bui in job.await_args.kwargs["existing"]


@pytest.mark.anyio
async def test_does_nothing_when_every_hour_is_complete(mocker: MockerFixture, job):
    use_s3(mocker, s3_with_complete_hours(hours_before(CURRENT_HOUR, 60) | {CURRENT_HOUR}))

    await run_sfms_hourly_actuals(CURRENT_HOUR)

    job.assert_not_awaited()


@pytest.fixture
def hour_run(mocker: MockerFixture, monkeypatch):
    """One hour's run, with its steps mocked."""
    monkeypatch.setenv("OBJECT_STORE_BUCKET", "test-bucket")

    @asynccontextmanager
    async def _session_scope():
        yield MagicMock()

    mocker.patch(f"{MODULE}.get_async_write_session_scope", _session_scope)
    save_run = mocker.patch(f"{MODULE}.save_sfms_run", new_callable=AsyncMock, return_value=7)
    return {
        "save_run": save_run,
        "execute": mocker.patch.object(
            RasterGraph, "execute", autospec=True, return_value=GraphResult(FWI_KEYS)
        ),
    }


def a_wfwx_api(hourlies=None) -> MagicMock:
    wfwx_api = MagicMock()
    wfwx_api.get_sfms_hourly_weather_all_stations = AsyncMock(
        return_value=[MagicMock(code=101), MagicMock(code=102)] if hourlies is None else hourlies
    )
    return wfwx_api


DAILY_BUI = "sfms_ng/actual/2025/07/04/bui_20250704.tif"
"""The daily BUI 21:00 reads: today's, since it's after 20:00 UTC."""


def weather_of(hour: datetime) -> set[str]:
    addresser = SFMSNGRasterAddresser()
    return {
        addresser.get_weather_key(hour, param, RunType.ACTUAL, HOURLY_CADENCE)
        for param in SFMSInterpolatedWeatherParameter
    }


async def run_one_hour(reset_from_stations: bool, hourlies=None, wfwx_api=None, existing=()):
    s3_client = MagicMock()
    s3_client.all_objects_exist = AsyncMock(return_value=True)
    return await run_sfms_hourly_actual(
        CURRENT_HOUR,
        existing=set(existing),
        reset_from_stations=reset_from_stations,
        wfwx_api=wfwx_api or a_wfwx_api(hourlies),
        s3_client=s3_client,
        raster_addresser=SFMSNGRasterAddresser(),
        fuel_type_raster=MagicMock(year=2025, object_store_path="sfms/fuel/2025/fuel.tif"),
    )


@pytest.mark.anyio
@pytest.mark.parametrize(
    "reset_from_stations",
    [False, True],
    ids=["forward from the previous hour", "reset from stations"],
)
async def test_an_hour_runs_the_hourly_graph(hour_run, reset_from_stations):
    fwi_keys = await run_one_hour(reset_from_stations)

    assert fwi_keys == FWI_KEYS
    assert hour_run["save_run"].await_args.kwargs["cadence"] == HOURLY_CADENCE
    (graph, ctx, station_hourlies), kwargs = hour_run["execute"].await_args
    assert graph is HOURLY_GRAPH
    assert [hourly.code for hourly in station_hourlies] == [101, 102]
    # the hour has no weather yet, so the graph interpolates it
    assert kwargs["provided"] is None
    assert ctx.target == Target(
        CURRENT_HOUR, RunType.ACTUAL, reset_from_stations=reset_from_stations
    )


@pytest.mark.anyio
async def test_an_hour_reuses_weather_that_is_already_interpolated(hour_run):
    fwi_keys = await run_one_hour(False, existing=weather_of(CURRENT_HOUR) | {DAILY_BUI})

    assert fwi_keys == FWI_KEYS
    # handed to the graph as provided, so its weather node doesn't run
    _, kwargs = hour_run["execute"].await_args
    assert set(kwargs["provided"].values()) == weather_of(CURRENT_HOUR)


@pytest.mark.anyio
async def test_an_hour_with_its_weather_but_no_daily_bui_starts_no_run(
    mocker: MockerFixture, hour_run
):
    # all winter, or until that evening's daily run writes the BUI
    wfwx_api = a_wfwx_api()
    save_sfms_run = mocker.patch(f"{MODULE}.save_sfms_run", new_callable=AsyncMock)

    fwi_keys = await run_one_hour(True, wfwx_api=wfwx_api, existing=weather_of(CURRENT_HOUR))

    assert fwi_keys == {}
    wfwx_api.get_sfms_hourly_weather_all_stations.assert_not_awaited()
    save_sfms_run.assert_not_awaited()
    hour_run["execute"].assert_not_awaited()


@pytest.mark.anyio
async def test_an_hour_without_station_observations_fails(hour_run):
    with pytest.raises(RuntimeError, match="No hourly station observations"):
        await run_one_hour(False, hourlies=[])


@pytest.mark.anyio
async def test_an_hour_uploads_a_manifest_tracing_its_seeds_and_outputs(
    mocker: MockerFixture, monkeypatch, tracked_jobs
):
    monkeypatch.setenv("OBJECT_STORE_BUCKET", "test-bucket")

    @asynccontextmanager
    async def _session_scope():
        yield MagicMock()

    mocker.patch(f"{MODULE}.get_async_write_session_scope", _session_scope)
    mocker.patch(f"{MODULE}.save_sfms_run", new_callable=AsyncMock, return_value=7)
    mocker.patch(
        "wps_sfms.raster_graph.nodes.weather.interpolate_weather",
        new_callable=AsyncMock,
        return_value=WEATHER_KEYS,
    )
    fwi_processor = MagicMock()
    fwi_processor.calculate_index = AsyncMock()
    mocker.patch("wps_sfms.raster_graph.nodes.fwi.FWIProcessor", return_value=fwi_processor)
    s3_client = MagicMock()
    s3_client.all_objects_exist = AsyncMock(return_value=True)
    s3_client.put_object = AsyncMock()

    fwi_keys = await run_sfms_hourly_actual(
        CURRENT_HOUR,
        existing=set(),
        reset_from_stations=False,
        wfwx_api=a_wfwx_api(),
        s3_client=s3_client,
        raster_addresser=SFMSNGRasterAddresser(),
        fuel_type_raster=MagicMock(year=2025, object_store_path="sfms/fuel/2025/fuel.tif"),
    )

    s3_client.put_object.assert_awaited_once()
    upload = s3_client.put_object.await_args.kwargs
    manifest = json.loads(upload["body"])
    assert upload["key"].startswith("sfms_ng/runs/actual/hourly/2025/07/04/")
    assert manifest["status"] == "success"
    assert manifest["sfms_run_id"] == 7
    assert manifest["for_date"] == "2025-07-04"
    # 21:00 starts from the 20:00 FFMC and, being after 20:00 UTC, today's daily BUI
    assert manifest["input"]["seed_rasters"] == {
        "ffmc": "sfms_ng/actual/hourly/2025/07/04/20/ffmc_2025070420.tif",
        "bui": "sfms_ng/actual/2025/07/04/bui_20250704.tif",
    }
    assert manifest["output"]["fwi"] == {param.value: key for param, key in fwi_keys.items()}
    assert manifest["output"]["fwi"]["ffmc"] == (
        "sfms_ng/actual/hourly/2025/07/04/21/ffmc_2025070421.tif"
    )
    assert set(manifest["output"]["fwi"]) == {"ffmc", "isi", "fwi"}


@pytest.mark.anyio
@pytest.mark.parametrize("reset_from_stations", [False, True], ids=["forward", "reset"])
async def test_an_hour_missing_its_daily_bui_still_calculates_all_but_fwi(
    mocker: MockerFixture, monkeypatch, tracked_jobs, reset_from_stations: bool
):
    monkeypatch.setenv("OBJECT_STORE_BUCKET", "test-bucket")

    @asynccontextmanager
    async def _session_scope():
        yield MagicMock()

    mocker.patch(f"{MODULE}.get_async_write_session_scope", _session_scope)
    mocker.patch(f"{MODULE}.save_sfms_run", new_callable=AsyncMock, return_value=7)
    interpolate_weather = mocker.patch(
        "wps_sfms.raster_graph.nodes.weather.interpolate_weather",
        new_callable=AsyncMock,
        return_value=WEATHER_KEYS,
    )
    fwi_processor = MagicMock()
    fwi_processor.calculate_index = AsyncMock()
    mocker.patch("wps_sfms.raster_graph.nodes.fwi.FWIProcessor", return_value=fwi_processor)
    interpolator = MagicMock()
    interpolator.process = AsyncMock()
    mocker.patch("wps_sfms.raster_graph.nodes.fwi.Interpolator", return_value=interpolator)
    daily_bui = "sfms_ng/actual/2025/07/04/bui_20250704.tif"
    s3_client = MagicMock()
    s3_client.all_objects_exist = AsyncMock(side_effect=lambda *keys: daily_bui not in keys)
    s3_client.put_object = AsyncMock()

    fwi_keys = await run_sfms_hourly_actual(
        CURRENT_HOUR,
        existing=set(),
        reset_from_stations=reset_from_stations,
        wfwx_api=a_wfwx_api(),
        s3_client=s3_client,
        raster_addresser=SFMSNGRasterAddresser(),
        fuel_type_raster=MagicMock(year=2025, object_store_path="sfms/fuel/2025/fuel.tif"),
    )

    assert set(fwi_keys) == {FWIParameter.FFMC, FWIParameter.ISI}
    interpolate_weather.assert_awaited_once()
    # FFMC and ISI don't read the daily BUI, so only FWI is skipped
    ffmc_job = (
        SFMSRunLogJobName.HOURLY_FFMC_INTERPOLATION
        if reset_from_stations
        else SFMSRunLogJobName.HOURLY_FFMC_CALCULATION
    )
    assert tracked_jobs == [ffmc_job, SFMSRunLogJobName.HOURLY_ISI_CALCULATION]
    manifest = json.loads(s3_client.put_object.await_args.kwargs["body"])
    assert set(manifest["output"]["fwi"]) == {"ffmc", "isi"}
    assert manifest["status"] == "failed"
    assert manifest["failed_step"] == "fwi_seed_check"
    # 21:00 is after 20:00 UTC, so it reads today's daily BUI
    assert f"bui={daily_bui}" in manifest["failure_message"]


@pytest.mark.anyio
async def test_an_hour_with_its_ffmc_but_no_daily_bui_calculates_the_next_forward(
    mocker: MockerFixture, job, hour_run
):
    """In winter there's no daily BUI, so FWI is skipped, but FFMC still carries forward."""
    use_s3(
        mocker,
        s3_with_complete_hours(
            hours_before(CURRENT_HOUR - timedelta(hours=1), 60), daily_bui=False
        ),
    )
    # the real hour run, with its graph mocked to produce all but FWI
    job.side_effect = run_sfms_hourly_actual
    mocker.patch(f"{MODULE}.WfwxApi", return_value=a_wfwx_api())
    hour_run["execute"].return_value = GraphResult(
        {FWIParameter.FFMC: "ffmc.tif", FWIParameter.ISI: "isi.tif"},
        missing_seeds=(f"bui={DAILY_BUI}",),
        skipped_nodes=("fwi",),
    )

    await run_sfms_hourly_actuals(CURRENT_HOUR)

    targets = [call.args[1].target for call in hour_run["execute"].await_args_list]
    assert [target.target_datetime for target in targets] == [
        CURRENT_HOUR - timedelta(hours=1),
        CURRENT_HOUR,
    ]
    # the hour before wrote its FFMC, so neither hour resets from stations
    assert [target.reset_from_stations for target in targets] == [False, False]


def test_main_runs_up_to_the_current_hour(mocker: MockerFixture):
    mocker.patch.object(sys, "argv", ["sfms_hourly_actuals.py"])
    mocker.patch(f"{MODULE}.get_utc_now", return_value=CURRENT_HOUR.replace(minute=40, second=12))
    run = mocker.patch(f"{MODULE}.run_sfms_hourly_actuals", new_callable=AsyncMock)

    with pytest.raises(SystemExit) as exit_info:
        sfms_hourly_actuals.main()

    assert exit_info.value.code == 0
    run.assert_awaited_once_with(CURRENT_HOUR)


def test_main_runs_as_the_given_hour(mocker: MockerFixture):
    mocker.patch.object(sys, "argv", ["sfms_hourly_actuals.py", "2025-07-04T21"])
    run = mocker.patch(f"{MODULE}.run_sfms_hourly_actuals", new_callable=AsyncMock)

    with pytest.raises(SystemExit) as exit_info:
        sfms_hourly_actuals.main()

    assert exit_info.value.code == 0
    run.assert_awaited_once_with(CURRENT_HOUR)


def test_main_rejects_an_hour_in_the_wrong_format(mocker: MockerFixture):
    mocker.patch.object(sys, "argv", ["sfms_hourly_actuals.py", "2025-07-04"])
    run = mocker.patch(f"{MODULE}.run_sfms_hourly_actuals", new_callable=AsyncMock)

    with pytest.raises(SystemExit) as exit_info:
        sfms_hourly_actuals.main()

    assert exit_info.value.code == 2
    run.assert_not_awaited()


def test_main_reports_a_failed_run(mocker: MockerFixture):
    mocker.patch.object(sys, "argv", ["sfms_hourly_actuals.py"])
    mocker.patch(f"{MODULE}.get_utc_now", return_value=CURRENT_HOUR)
    error = RuntimeError("Missing daily seeds for hourly FWI")
    mocker.patch(f"{MODULE}.run_sfms_hourly_actuals", new_callable=AsyncMock, side_effect=error)
    notify = mocker.patch(f"{MODULE}.send_chatops_notification")

    with pytest.raises(SystemExit) as exit_info:
        sfms_hourly_actuals.main()

    assert exit_info.value.code == os.EX_SOFTWARE
    notify.assert_called_once_with(":scream: Encountered error running SFMS hourly actuals", error)


@pytest.mark.anyio
async def test_fails_without_a_fuel_type_raster_for_the_year(mocker: MockerFixture, job):
    mocker.patch(
        f"{MODULE}.get_fuel_type_raster_by_year", new_callable=AsyncMock, return_value=None
    )
    s3_client = mocker.patch(f"{MODULE}.S3Client")

    with pytest.raises(RuntimeError, match="No fuel type raster found for 2025"):
        await run_sfms_hourly_actuals(CURRENT_HOUR)

    s3_client.assert_not_called()
    job.assert_not_awaited()
