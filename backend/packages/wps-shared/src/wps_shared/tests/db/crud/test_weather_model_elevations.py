from collections.abc import Iterator
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import Engine, create_engine, select, text
from sqlalchemy.orm import Session
from testcontainers.postgres import PostgresContainer
from wps_shared.db.crud.weather_models import (
    get_latest_station_prediction,
    get_model_runs_pending_elevation,
    store_model_station_elevations,
)
from wps_shared.db.models import Base
from wps_shared.db.models.model_station_elevation import ModelStationElevation
from wps_shared.db.models.weather_models import (
    PredictionModel,
    PredictionModelRunTimestamp,
    WeatherStationModelPrediction,
)
from wps_shared.tests.common import TESTCONTAINERS_POSTGRES_IMAGE
from wps_shared.weather_models import ModelEnum, ProjectionEnum

RUN = datetime(2026, 11, 16, tzinfo=timezone.utc)
FORECAST_TIME = RUN + timedelta(days=10, hours=20)
MODELS = [
    (1, ModelEnum.HRDPS, ProjectionEnum.HRDPS_LATLON),
    (2, ModelEnum.GDPS, ProjectionEnum.LATLON_15X_15),
    (3, ModelEnum.ECMWF, ProjectionEnum.ECMWF_LATLON_0_1),
    (4, ModelEnum.ECMWF, ProjectionEnum.ECMWF_LATLON),
]


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    with PostgresContainer(TESTCONTAINERS_POSTGRES_IMAGE) as postgres:
        engine = create_engine(postgres.get_connection_url())
        Base.metadata.create_all(
            engine,
            tables=[
                PredictionModel.__table__,
                PredictionModelRunTimestamp.__table__,
                WeatherStationModelPrediction.__table__,
                ModelStationElevation.__table__,
            ],
        )
        try:
            yield engine
        finally:
            engine.dispose()


@pytest.fixture
def db_session(engine: Engine) -> Iterator[Session]:
    # the container is shared, so each test starts with only its own rows
    with engine.begin() as connection:
        connection.execute(
            text(
                "TRUNCATE weather_station_model_predictions, model_station_elevations, "
                "prediction_model_run_timestamps, prediction_models"
            )
        )
    with Session(engine, autoflush=False) as session:
        session.add_all(
            PredictionModel(
                id=model_id, name=model.value, abbreviation=model.value, projection=projection.value
            )
            for model_id, model, projection in MODELS
        )
        session.flush()
        yield session


def model_run(
    model_id: int, hours: int, *, complete: bool = True, interpolated: bool = False
) -> PredictionModelRunTimestamp:
    return PredictionModelRunTimestamp(
        prediction_model_id=model_id,
        prediction_run_timestamp=RUN + timedelta(hours=hours),
        complete=complete,
        interpolated=interpolated,
    )


def elevation_interval(
    first: int, last: int, elevation: float, *, model_id: int = 1, station_code: int = 1
) -> ModelStationElevation:
    return ModelStationElevation(
        prediction_model_id=model_id,
        station_code=station_code,
        elevation=elevation,
        first_sampled_run_timestamp=RUN + timedelta(hours=first),
        last_sampled_run_timestamp=RUN + timedelta(hours=last),
    )


@pytest.mark.parametrize("model,model_id", [(ModelEnum.HRDPS, 1), (ModelEnum.ECMWF, 3)])
def test_pending_runs_respect_cutoff_model_and_completion(
    db_session: Session, model: ModelEnum, model_id: int
) -> None:
    db_session.add_all(
        [
            model_run(model_id, 0, interpolated=True),
            model_run(model_id, -24),
            model_run(model_id, -12, interpolated=True),
            model_run(model_id, -18, complete=False),
            model_run(model_id, -25),
            model_run(2, -6),
            model_run(4, -6),
            elevation_interval(-24, 0, 500, model_id=2),
            elevation_interval(-24, 0, 500, model_id=4),
        ]
    )
    db_session.flush()

    pending = get_model_runs_pending_elevation(db_session, model, RUN - timedelta(hours=24))

    assert pending == [(model_id, RUN + timedelta(hours=hours)) for hours in (-24, -12, 0)]


def test_pending_runs_stop_at_any_station_sample_from_that_or_a_later_run(
    db_session: Session,
) -> None:
    db_session.add_all([model_run(1, hours, interpolated=True) for hours in (0, -18, -24, -12, -6)])
    # one station sample is enough, even for runs before the interval's first bound
    db_session.add(elevation_interval(-12, -12, 500, station_code=99))
    db_session.flush()

    pending = get_model_runs_pending_elevation(
        db_session, ModelEnum.HRDPS, RUN - timedelta(hours=24)
    )

    assert pending == [(1, RUN + timedelta(hours=hours)) for hours in (-6, 0)]


@pytest.mark.parametrize(
    "model,model_id,initialization_hour",
    [
        (ModelEnum.HRDPS, 1, -30),
        (ModelEnum.HRDPS, 1, -6),
        (ModelEnum.HRDPS, 1, 0),
        (ModelEnum.HRDPS, 1, 6),
        (ModelEnum.HRDPS, 1, 12),
        (ModelEnum.HRDPS, 1, 18),
        (ModelEnum.ECMWF, 3, 6),
    ],
)
def test_predictions_keep_nulls_and_match_elevation_by_initialization(
    db_session: Session, model: ModelEnum, model_id: int, initialization_hour: int
) -> None:
    run = model_run(model_id, initialization_hour, interpolated=True)
    db_session.add_all(
        WeatherStationModelPrediction(
            prediction_model_run_timestamp=run,
            station_code=station_code,
            prediction_timestamp=FORECAST_TIME,
            tmp_tgl_2=20,
            create_date=RUN,
            update_date=RUN,
        )
        for station_code in (1, 2, 3)
    )
    db_session.add_all(
        [
            elevation_interval(-24, -12, 900, model_id=model_id),
            elevation_interval(0, 12, 0, model_id=model_id),
            elevation_interval(-24, -12, 950, model_id=model_id, station_code=2),
            elevation_interval(0, 12, 1234.57, model_id=model_id, station_code=2),
            elevation_interval(-36, 24, 777, model_id=model_id, station_code=4),
            elevation_interval(-36, 24, 888, model_id=2, station_code=3),
            elevation_interval(-36, 24, 999, model_id=2),
        ]
    )
    db_session.flush()

    predictions = get_latest_station_prediction(
        db_session, [1, 2, 3], FORECAST_TIME.replace(hour=0), FORECAST_TIME.replace(hour=23)
    ).all()

    covered = 0 <= initialization_hour <= 12
    assert sorted((row.station_code, row.model_elevation) for row in predictions) == [
        (1, 0 if covered else None),
        (2, 1234.57 if covered else None),
        (3, None),
    ]
    assert all(row.abbreviation == model.value for row in predictions)
    assert all(row.prediction_timestamp == FORECAST_TIME for row in predictions)
    assert all(row.prediction_run_timestamp == run.prediction_run_timestamp for row in predictions)


@pytest.mark.parametrize(
    "existing,sample,expected",
    [
        ([], 0.0, [(0, 0, 0.0)]),
        ([(-12, -6, 500)], 500.004, [(-12, 0, 500)]),
        ([(-12, -6, 500.0000000001)], 500, [(-12, 0, 500.0000000001)]),
        ([(-12, -6, 500)], 500.01, [(-12, -6, 500), (0, 0, 500.01)]),
        ([(-24, -18, 500), (-12, -6, 600)], 500, [(-24, -18, 500), (-12, -6, 600), (0, 0, 500)]),
        ([(-24, -18, 500), (-12, -6, 600)], 600, [(-24, -18, 500), (-12, 0, 600)]),
        ([(-12, 0, 500)], 600, [(-12, 0, 500)]),
        ([(6, 12, 500)], 600, [(6, 12, 500)]),
        ([(-12, -6, 500)], None, [(-12, -6, 500)]),
    ],
)
def test_chronological_interval_updates(
    db_session: Session,
    existing: list[tuple[int, int, float]],
    sample: float | None,
    expected: list[tuple[int, int, float]],
) -> None:
    # insertion order should not decide which historical interval gets extended
    db_session.add_all(elevation_interval(*row) for row in reversed(existing))
    db_session.commit()

    store_model_station_elevations(db_session, 1, RUN, {1: sample})
    db_session.commit()
    db_session.expire_all()

    intervals = db_session.scalars(
        select(ModelStationElevation).order_by(ModelStationElevation.first_sampled_run_timestamp)
    ).all()
    assert [
        (
            int((row.first_sampled_run_timestamp - RUN).total_seconds() / 3600),
            int((row.last_sampled_run_timestamp - RUN).total_seconds() / 3600),
            row.elevation,
        )
        for row in intervals
    ] == expected


def test_storing_elevations_keeps_stations_and_models_separate(db_session: Session) -> None:
    db_session.add_all(
        [
            elevation_interval(-12, -6, 500),
            elevation_interval(-12, -6, 600, station_code=2),
            elevation_interval(-12, -6, 700, model_id=2),
        ]
    )
    db_session.commit()

    store_model_station_elevations(db_session, 1, RUN, {1: 500, 2: 650, 3: None})
    db_session.commit()
    db_session.expire_all()

    intervals = db_session.scalars(
        select(ModelStationElevation).order_by(
            ModelStationElevation.prediction_model_id,
            ModelStationElevation.station_code,
            ModelStationElevation.first_sampled_run_timestamp,
        )
    ).all()
    assert [
        (
            row.prediction_model_id,
            row.station_code,
            row.elevation,
            row.first_sampled_run_timestamp,
            row.last_sampled_run_timestamp,
        )
        for row in intervals
    ] == [
        (1, 1, 500, RUN - timedelta(hours=12), RUN),
        (1, 2, 600, RUN - timedelta(hours=12), RUN - timedelta(hours=6)),
        (1, 2, 650, RUN, RUN),
        (2, 1, 700, RUN - timedelta(hours=12), RUN - timedelta(hours=6)),
    ]
