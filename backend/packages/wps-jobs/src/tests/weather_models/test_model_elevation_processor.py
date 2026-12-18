import importlib
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, Mock

import pytest
from sqlalchemy.exc import IntegrityError
from weather_model_jobs import model_elevation_processor as ingestion
from wps_shared.db.crud import weather_models as crud
from wps_shared.schemas.stations import WeatherStation
from wps_shared.weather_models import ModelEnum

RUN = datetime(2026, 11, 16, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def chatops_notification(monkeypatch: pytest.MonkeyPatch) -> Mock:
    notification = Mock()
    monkeypatch.setattr(ingestion, "send_chatops_notification", notification)
    monkeypatch.setattr(ingestion, "get_utc_now", lambda: RUN)
    return notification


def station(code: int) -> WeatherStation:
    return WeatherStation(code=code, name=f"Station {code}", lat=50.9, long=-129.9)


def empty_interval_session() -> MagicMock:
    session = MagicMock()
    session.scalars.return_value = []
    return session


@pytest.fixture(autouse=True)
def write_sessions(monkeypatch: pytest.MonkeyPatch) -> list[MagicMock]:
    sessions = []

    def new_session() -> MagicMock:
        session = empty_interval_session()
        sessions.append(session)
        return session

    monkeypatch.setattr("wps_shared.db.database._get_write_session", new_session)
    return sessions


def test_processing_samples_all_supplied_stations(
    monkeypatch: pytest.MonkeyPatch, write_sessions: list[MagicMock]
) -> None:
    select_runs = Mock(return_value=[(41, RUN)])
    monkeypatch.setattr(ingestion, "get_model_runs_pending_elevation", select_runs)

    def sample_elevations(*args) -> dict[int, float | None]:
        assert len(write_sessions) == 1
        write_sessions[0].close.assert_called_once()
        return {2: 1234.567, 3: None}

    sample = Mock(side_effect=sample_elevations)
    monkeypatch.setattr(ingestion.ModelElevationSampler, "download_and_sample", sample)
    stations = [station(1), station(2), station(3)]
    ingestion.ModelElevationProcessor(stations).process(ModelEnum.HRDPS)
    selection_session, storage_session = write_sessions
    select_runs.assert_called_once_with(
        selection_session, ModelEnum.HRDPS, RUN - timedelta(hours=24)
    )
    sample.assert_called_once_with("HRDPS", RUN, stations)
    row = storage_session.add.call_args.args[0]
    assert (row.station_code, row.elevation) == (2, 1234.57)
    assert row.first_sampled_run_timestamp == row.last_sampled_run_timestamp == RUN
    storage_session.commit.assert_called_once()
    storage_session.close.assert_called_once()


@pytest.mark.parametrize("stations", [[], [station(1)]])
def test_empty_station_list_or_covered_runs_skip_download(
    monkeypatch: pytest.MonkeyPatch,
    stations: list[WeatherStation],
) -> None:
    select_runs = Mock(return_value=[])
    monkeypatch.setattr(ingestion, "get_model_runs_pending_elevation", select_runs)
    sample = Mock()
    monkeypatch.setattr(ingestion.ModelElevationSampler, "download_and_sample", sample)
    ingestion.ModelElevationProcessor(stations).process(ModelEnum.HRDPS)
    sample.assert_not_called()
    if not stations:
        select_runs.assert_not_called()


@pytest.mark.parametrize("failure_step", ["query", "sample", "commit"])
def test_run_failure_is_isolated(
    monkeypatch: pytest.MonkeyPatch, failure_step: str, chatops_notification: Mock
) -> None:
    runs = [(41, RUN), (41, RUN + timedelta(hours=6))]
    monkeypatch.setattr(ingestion, "get_model_runs_pending_elevation", Mock(return_value=runs))
    selection_session, failed_session, later_session = [empty_interval_session() for _ in range(3)]
    sessions = [selection_session, failed_session, later_session]
    if failure_step == "sample":
        sessions.remove(failed_session)
    monkeypatch.setattr("wps_shared.db.database._get_write_session", Mock(side_effect=sessions))
    error = IntegrityError("write failed", {}, Exception("unavailable"))
    if failure_step == "query":
        failed_session.scalars.side_effect = error
    sample = (
        Mock(side_effect=[error, {1: 500}])
        if failure_step == "sample"
        else Mock(return_value={1: 500})
    )
    monkeypatch.setattr(ingestion.ModelElevationSampler, "download_and_sample", sample)
    if failure_step == "commit":
        failed_session.commit.side_effect = error
    ingestion.ModelElevationProcessor([station(1)]).process(ModelEnum.HRDPS)
    later_session.commit.assert_called_once()
    later_session.rollback.assert_not_called()
    later_session.close.assert_called_once()
    if failure_step != "sample":
        failed_session.rollback.assert_called_once()
        failed_session.close.assert_called_once()
    assert chatops_notification.call_args.args[1] is error
    assert chatops_notification.call_args.kwargs["severity"] == "warning"


def test_selection_failure_is_reported_without_sampling(
    monkeypatch: pytest.MonkeyPatch,
    chatops_notification: Mock,
    write_sessions: list[MagicMock],
) -> None:
    error = RuntimeError("database unavailable")
    monkeypatch.setattr(ingestion, "get_model_runs_pending_elevation", Mock(side_effect=error))
    sample = Mock()
    monkeypatch.setattr(ingestion.ModelElevationSampler, "download_and_sample", sample)
    ingestion.ModelElevationProcessor([station(1)]).process(ModelEnum.HRDPS)
    sample.assert_not_called()
    write_sessions[0].rollback.assert_called_once()
    write_sessions[0].close.assert_called_once()
    assert chatops_notification.call_args.args[1] is error


def test_notification_failure_does_not_block_later_runs(
    monkeypatch: pytest.MonkeyPatch, chatops_notification: Mock
) -> None:
    runs = [(41, RUN), (41, RUN + timedelta(hours=6))]
    monkeypatch.setattr(ingestion, "get_model_runs_pending_elevation", Mock(return_value=runs))
    processor = ingestion.ModelElevationProcessor([station(1)])
    process_run = Mock(side_effect=[OSError("surface unavailable"), None])
    monkeypatch.setattr(processor, "process_run", process_run)
    chatops_notification.side_effect = RuntimeError("ChatOps unavailable")
    processor.process(ModelEnum.HRDPS)
    assert process_run.call_count == 2


def prepare_job_elevations(
    monkeypatch: pytest.MonkeyPatch, events: list[str], failure_step: str
) -> list[MagicMock]:
    weather_session, selection_session, elevation_session, interpolation_session = [
        empty_interval_session() for _ in range(4)
    ]
    weather_session.commit.side_effect = lambda: events.append("weather committed")
    elevation_session.commit.side_effect = lambda: events.append("elevation committed")
    sessions = [weather_session, selection_session, elevation_session, interpolation_session]
    if failure_step == "sample":
        sessions.remove(elevation_session)
    if failure_step == "commit":
        elevation_session.commit.side_effect = IntegrityError("write failed", {}, Exception())
    monkeypatch.setattr("wps_shared.db.database._get_write_session", Mock(side_effect=sessions))
    select_runs = Mock()
    select_runs.return_value = [(41, RUN)]
    monkeypatch.setattr(ingestion, "get_model_runs_pending_elevation", select_runs)

    def sample(*args) -> dict[int, float]:
        weather_session.close.assert_called_once()
        selection_session.close.assert_called_once()
        events.append("elevation")
        if failure_step == "sample":
            raise OSError("unavailable")
        return {1: 1234.5}

    monkeypatch.setattr(ingestion.ModelElevationSampler, "download_and_sample", sample)
    return sessions


@pytest.mark.parametrize(
    "module_name,job_class,model",
    [
        ("env_canada", "EnvCanada", "HRDPS"),
        ("noaa", "NOAA", "GFS"),
    ],
)
@pytest.mark.parametrize("failure_step", ["none", "sample", "commit"])
def test_weather_jobs_collect_elevations_before_interpolation(
    monkeypatch: pytest.MonkeyPatch,
    module_name: str,
    job_class: str,
    model: str,
    failure_step: str,
) -> None:
    module = importlib.import_module(f"weather_model_jobs.{module_name}")
    monkeypatch.setattr(module.sys, "argv", [module_name, model])
    events = []
    sessions = prepare_job_elevations(monkeypatch, events, failure_step)
    weather = MagicMock()
    weather.grib_processor.stations = [station(1)]
    weather.process.side_effect = lambda: events.append("weather")
    monkeypatch.setattr(module, job_class, Mock(return_value=weather))
    monkeypatch.setattr(module, "judge_run", Mock(return_value=1))
    interpolation = Mock()
    interpolation.process.side_effect = lambda _: events.append("interpolation")
    interpolation_factory = Mock(return_value=interpolation)
    monkeypatch.setattr(module, "ModelValueProcessor", interpolation_factory)
    module.process_models()
    expected = ["weather", "weather committed", "elevation"]
    if failure_step == "none":
        expected.append("elevation committed")
    assert events == expected + ["interpolation"]
    interpolation_factory.assert_called_once_with(sessions[-1])
    for session in sessions:
        session.close.assert_called_once()
    if failure_step == "commit":
        sessions[2].rollback.assert_called_once()


@pytest.mark.anyio
@pytest.mark.parametrize("failure_step", ["none", "sample", "commit"])
async def test_ecmwf_collects_elevations_before_interpolation(
    monkeypatch: pytest.MonkeyPatch, failure_step: str
) -> None:
    module = importlib.import_module("weather_model_jobs.ecmwf")
    events = []
    sessions = prepare_job_elevations(monkeypatch, events, failure_step)

    async def stations() -> list[WeatherStation]:
        return [station(1)]

    monkeypatch.setattr(module, "get_stations_asynchronously", stations)
    weather = Mock()
    weather.model_type = ModelEnum.ECMWF
    weather.process.side_effect = lambda: events.append("weather")
    monkeypatch.setattr(module, "ECMWF", Mock(return_value=weather))
    interpolation = Mock()
    interpolation.process.side_effect = lambda: events.append("interpolation")
    interpolation_factory = Mock(return_value=interpolation)
    monkeypatch.setattr(module, "ECMWFPredictionProcessor", interpolation_factory)
    await module.process_models()
    expected = ["weather", "weather committed", "elevation"]
    if failure_step == "none":
        expected.append("elevation committed")
    assert events == expected + ["interpolation"]
    assert interpolation_factory.call_args.args[1].session is sessions[-1]
    for session in sessions:
        session.close.assert_called_once()
    if failure_step == "commit":
        sessions[2].rollback.assert_called_once()
