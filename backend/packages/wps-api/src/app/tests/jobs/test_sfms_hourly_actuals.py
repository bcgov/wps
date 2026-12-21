"""Tests for the SFMS hourly actuals job."""

import json
import os
import sys
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest
from pytest_mock import MockerFixture
from wps_sfms.hourly import HourlyRasterKeys
from wps_sfms.sfmsng_raster_addresser import SFMSNGRasterAddresser
from wps_sfms.steps.weather import WeatherKeys, weather_keys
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
WEATHER = WeatherKeys("temperature", "rh", "wind_speed", "wind_direction", "precipitation")
HOUR_RASTER_KEYS = HourlyRasterKeys(weather=WEATHER, ffmc="ffmc.tif", isi="isi.tif", fwi="fwi.tif")


def ffmc_of(hour: datetime) -> str:
    return SFMSNGRasterAddresser().get_index_key(
        hour, FWIParameter.FFMC, RunType.ACTUAL, HOURLY_CADENCE
    )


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
        f"{MODULE}.run_sfms_hourly_actual", new_callable=AsyncMock, return_value=HOUR_RASTER_KEYS
    )


def use_s3(mocker: MockerFixture, s3_client: MagicMock) -> None:
    s3_client.__aenter__ = AsyncMock(return_value=s3_client)
    s3_client.__aexit__ = AsyncMock(return_value=None)
    mocker.patch(f"{MODULE}.S3Client", return_value=s3_client)


def runs(run_hour: AsyncMock) -> list[tuple[datetime, str | None]]:
    """Each hour run, and the FFMC it was handed to calculate forward from."""
    return [(call.args[0], call.kwargs["previous_ffmc"]) for call in run_hour.await_args_list]


@pytest.mark.anyio
async def test_calculates_forward_from_the_hour_before_the_gap(mocker: MockerFixture, job):
    first_hour = CURRENT_HOUR - timedelta(hours=1)
    use_s3(mocker, s3_with_complete_hours(hours_before(first_hour, 60)))

    await run_sfms_hourly_actuals(CURRENT_HOUR)

    # the first hour reads the FFMC an earlier run wrote, the next the one the first hour wrote
    assert runs(job) == [
        (first_hour, ffmc_of(first_hour - HOURLY_CADENCE.step)),
        (CURRENT_HOUR, HOUR_RASTER_KEYS.ffmc),
    ]


@pytest.mark.anyio
async def test_resets_ffmc_from_stations_when_no_hour_before_the_gap_is_complete(
    mocker: MockerFixture, job
):
    use_s3(mocker, s3_with_complete_hours(set()))

    await run_sfms_hourly_actuals(CURRENT_HOUR)

    # only the first hour resets: the rest calculate forward from the hour before
    assert [previous_ffmc for _, previous_ffmc in runs(job)] == [None] + [HOUR_RASTER_KEYS.ffmc] * (
        LOOKBACK_HOURS - 1
    )


@pytest.mark.anyio
async def test_resets_ffmc_after_an_hour_that_started_no_run_and_has_no_ffmc(
    mocker: MockerFixture, job
):
    use_s3(mocker, s3_with_complete_hours(hours_before(CURRENT_HOUR - timedelta(hours=2), 60)))
    job.side_effect = [HOUR_RASTER_KEYS, None, HOUR_RASTER_KEYS]

    await run_sfms_hourly_actuals(CURRENT_HOUR)

    # the hour after it has no FFMC to calculate forward from, so it resets from stations
    assert [previous_ffmc for _, previous_ffmc in runs(job)][1:] == [HOUR_RASTER_KEYS.ffmc, None]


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
    job.side_effect = [None, HOUR_RASTER_KEYS]

    await run_sfms_hourly_actuals(CURRENT_HOUR)

    assert runs(job)[1] == (CURRENT_HOUR, ffmc_of(without_fwi))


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
    """One hour's run, with its run and the pipeline it starts mocked."""
    monkeypatch.setenv("OBJECT_STORE_BUCKET", "test-bucket")

    @asynccontextmanager
    async def _session_scope():
        yield MagicMock()

    mocker.patch(f"{MODULE}.get_async_write_session_scope", _session_scope)
    save_run = mocker.patch(f"{MODULE}.save_sfms_run", new_callable=AsyncMock, return_value=7)
    return {
        "save_run": save_run,
        "run_hour": mocker.patch(
            f"{MODULE}.run_hour", new_callable=AsyncMock, return_value=HOUR_RASTER_KEYS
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
PREVIOUS_FFMC = "sfms_ng/actual/hourly/2025/07/04/20/ffmc_2025070420.tif"


def weather_of(hour: datetime) -> WeatherKeys:
    return weather_keys(SFMSNGRasterAddresser(), hour, RunType.ACTUAL, HOURLY_CADENCE)


async def run_one_hour(previous_ffmc, hourlies=None, wfwx_api=None, existing=(), s3_client=None):
    return await run_sfms_hourly_actual(
        CURRENT_HOUR,
        existing=set(existing),
        previous_ffmc=previous_ffmc,
        wfwx_api=wfwx_api or a_wfwx_api(hourlies),
        s3_client=s3_client or MagicMock(),
        raster_addresser=SFMSNGRasterAddresser(),
        fuel_type_raster=MagicMock(year=2025, object_store_path="sfms/fuel/2025/fuel.tif"),
    )


@pytest.mark.anyio
@pytest.mark.parametrize(
    "previous_ffmc",
    [PREVIOUS_FFMC, None],
    ids=["forward from the previous hour", "reset from stations"],
)
async def test_an_hour_runs_with_the_ffmc_and_daily_bui_it_reads(hour_run, previous_ffmc):
    hour_raster_keys = await run_one_hour(previous_ffmc, existing={DAILY_BUI})

    assert hour_raster_keys == HOUR_RASTER_KEYS
    assert hour_run["save_run"].await_args.kwargs["cadence"] == HOURLY_CADENCE
    (run_context, station_hourlies), kwargs = hour_run["run_hour"].await_args
    assert run_context.target_datetime == CURRENT_HOUR
    assert run_context.run_type == RunType.ACTUAL
    assert run_context.cadence == HOURLY_CADENCE
    assert [hourly.code for hourly in station_hourlies] == [101, 102]
    assert kwargs == {
        # the hour has no weather yet, so the run interpolates it
        "interpolated_weather": None,
        "previous_ffmc": previous_ffmc,
        "daily_bui": DAILY_BUI,
    }


@pytest.mark.anyio
async def test_an_hour_reuses_weather_that_is_already_interpolated(hour_run):
    existing = set(weather_of(CURRENT_HOUR).by_parameter().values()) | {DAILY_BUI}

    await run_one_hour(PREVIOUS_FFMC, existing=existing)

    assert hour_run["run_hour"].await_args.kwargs["interpolated_weather"] == weather_of(
        CURRENT_HOUR
    )


@pytest.mark.anyio
async def test_an_hour_without_a_daily_bui_is_run_without_one(hour_run):
    await run_one_hour(PREVIOUS_FFMC)

    assert hour_run["run_hour"].await_args.kwargs["daily_bui"] is None


@pytest.mark.anyio
async def test_an_hour_with_its_weather_but_no_daily_bui_starts_no_run(hour_run):
    # all winter, or until that evening's daily run writes the BUI
    wfwx_api = a_wfwx_api()
    existing = set(weather_of(CURRENT_HOUR).by_parameter().values())

    hour_raster_keys = await run_one_hour(None, wfwx_api=wfwx_api, existing=existing)

    assert hour_raster_keys is None
    wfwx_api.get_sfms_hourly_weather_all_stations.assert_not_awaited()
    hour_run["save_run"].assert_not_awaited()
    hour_run["run_hour"].assert_not_awaited()


@pytest.mark.anyio
async def test_an_hour_without_station_observations_fails(hour_run):
    with pytest.raises(RuntimeError, match="No hourly station observations"):
        await run_one_hour(PREVIOUS_FFMC, hourlies=[])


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
        "wps_sfms.hourly.interpolate_weather",
        new_callable=AsyncMock,
        return_value=weather_of(CURRENT_HOUR),
    )
    fwi_processor = MagicMock()
    fwi_processor.calculate_index = AsyncMock()
    mocker.patch("wps_sfms.steps.fwi.FWIProcessor", return_value=fwi_processor)
    s3_client = MagicMock()
    s3_client.put_object = AsyncMock()

    hour_raster_keys = await run_one_hour(PREVIOUS_FFMC, existing={DAILY_BUI}, s3_client=s3_client)

    s3_client.put_object.assert_awaited_once()
    upload = s3_client.put_object.await_args.kwargs
    manifest = json.loads(upload["body"])
    assert upload["key"].startswith("sfms_ng/runs/actual/hourly/2025/07/04/")
    assert manifest["status"] == "success"
    assert manifest["sfms_run_id"] == 7
    assert manifest["for_date"] == "2025-07-04"
    # 21:00 starts from the 20:00 FFMC and, being after 20:00 UTC, today's daily BUI
    assert manifest["input"]["seed_rasters"] == {"ffmc": PREVIOUS_FFMC, "bui": DAILY_BUI}
    assert manifest["output"]["fwi"] == {
        "ffmc": hour_raster_keys.ffmc,
        "isi": hour_raster_keys.isi,
        "fwi": hour_raster_keys.fwi,
    }
    assert hour_raster_keys.ffmc == "sfms_ng/actual/hourly/2025/07/04/21/ffmc_2025070421.tif"
    assert tracked_jobs == [
        SFMSRunLogJobName.HOURLY_FFMC_CALCULATION,
        SFMSRunLogJobName.HOURLY_ISI_CALCULATION,
        SFMSRunLogJobName.HOURLY_FWI_CALCULATION,
    ]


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
    # the real hour run, with the pipeline it starts mocked to produce all but FWI
    job.side_effect = run_sfms_hourly_actual
    mocker.patch(f"{MODULE}.WfwxApi", return_value=a_wfwx_api())
    hour_run["run_hour"].return_value = HourlyRasterKeys(
        weather=WEATHER, ffmc="ffmc.tif", isi="isi.tif", fwi=None
    )

    await run_sfms_hourly_actuals(CURRENT_HOUR)

    calls = hour_run["run_hour"].await_args_list
    assert [call.args[0].target_datetime for call in calls] == [
        CURRENT_HOUR - timedelta(hours=1),
        CURRENT_HOUR,
    ]
    # the hour before wrote its FFMC, so neither hour resets from stations
    assert [call.kwargs["previous_ffmc"] for call in calls] == [
        ffmc_of(CURRENT_HOUR - timedelta(hours=2)),
        "ffmc.tif",
    ]
    assert [call.kwargs["daily_bui"] for call in calls] == [None, None]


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
    error = RuntimeError("No hourly station observations found")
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
