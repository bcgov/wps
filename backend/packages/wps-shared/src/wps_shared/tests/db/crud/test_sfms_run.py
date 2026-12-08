from contextlib import asynccontextmanager
from datetime import date, datetime, timezone
from pathlib import Path
from runpy import run_path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.future import select
from testcontainers.postgres import PostgresContainer
from wps_shared.db.crud.sfms_run import (
    get_sfms_insights_bounds,
    save_sfms_run,
    save_sfms_run_log,
    track_sfms_run,
    update_sfms_run_log,
)
from wps_shared.db.models.auto_spatial_advisory import RunTypeEnum
from wps_shared.db.models.sfms_run import (
    SFMSRun,
    SFMSRunCadence,
    SFMSRunLog,
    SFMSRunLogJobName,
    SFMSRunLogStatus,
)
from wps_shared.tests.common import TESTCONTAINERS_POSTGRES_IMAGE

test_target_date = date(2025, 7, 15)
test_completed_at = datetime(2025, 7, 15, 20, 45, 0, tzinfo=timezone.utc)


@pytest.fixture(scope="function")
def postgres_container():
    with PostgresContainer(TESTCONTAINERS_POSTGRES_IMAGE) as postgres:
        yield postgres


@pytest.fixture(scope="function")
async def engine(postgres_container):
    sync_url = postgres_container.get_connection_url()
    db_url = sync_url.replace("postgresql+psycopg2://", "postgresql+asyncpg://")

    engine = create_async_engine(db_url, echo=False)

    async with engine.begin() as conn:
        await conn.run_sync(SFMSRun.__table__.create)
        # Insert a mock sfms_run record
        await conn.execute(
            text("""INSERT INTO sfms_run (run_type, target_date, run_datetime, stations, cadence)
                 VALUES ('actual', '2026-02-01', '2026-02-02 16:32:15.294322-08', ARRAY[1, 2, 3], 'daily');""")
        )
        await conn.run_sync(SFMSRunLog.__table__.create)

    yield engine

    await engine.dispose()


@pytest.fixture(scope="function")
async def session_factory(engine):
    return async_sessionmaker(engine, expire_on_commit=False)


@pytest.fixture(scope="function")
async def async_session(session_factory):
    async with session_factory() as session:
        yield session


@pytest.mark.anyio
async def test_save_sfms_run_log(async_session: AsyncSession):
    """Test inserting a new run log record and getting back its id."""
    log_id = await save_sfms_run_log(
        async_session,
        SFMSRunLogJobName.TEMPERATURE_INTERPOLATION,
        SFMSRunLogStatus.RUNNING,
        1,
    )
    await async_session.commit()

    assert log_id is not None
    assert isinstance(log_id, int)

    result = await async_session.execute(select(SFMSRunLog).where(SFMSRunLog.id == log_id))
    saved = result.scalar_one()
    assert saved.job_name == SFMSRunLogJobName.TEMPERATURE_INTERPOLATION
    assert saved.status == SFMSRunLogStatus.RUNNING
    assert saved.completed_at is None
    assert saved.sfms_run_id == 1


@pytest.mark.anyio
async def test_update_sfms_run_log_success(async_session: AsyncSession):
    """Test updating a run log to success status with completed_at."""
    log_id = await save_sfms_run_log(
        async_session,
        SFMSRunLogJobName.TEMPERATURE_INTERPOLATION,
        SFMSRunLogStatus.RUNNING,
        1,
    )
    await async_session.commit()

    await update_sfms_run_log(
        async_session, log_id, status=SFMSRunLogStatus.SUCCESS, completed_at=test_completed_at
    )
    await async_session.commit()

    result = await async_session.execute(select(SFMSRunLog).where(SFMSRunLog.id == log_id))
    updated = result.scalar_one()
    assert updated.status == SFMSRunLogStatus.SUCCESS
    assert updated.completed_at == test_completed_at


@pytest.mark.anyio
async def test_update_sfms_run_log_failed(async_session: AsyncSession):
    """Test updating a run log to failed status."""
    log_id = await save_sfms_run_log(
        async_session,
        SFMSRunLogJobName.TEMPERATURE_INTERPOLATION,
        SFMSRunLogStatus.RUNNING,
        1,
    )
    await async_session.commit()

    await update_sfms_run_log(
        async_session, log_id, status=SFMSRunLogStatus.FAILED, completed_at=test_completed_at
    )
    await async_session.commit()

    result = await async_session.execute(select(SFMSRunLog).where(SFMSRunLog.id == log_id))
    updated = result.scalar_one()
    assert updated.status == SFMSRunLogStatus.FAILED
    assert updated.completed_at == test_completed_at


@pytest.mark.anyio
async def test_multiple_run_logs(async_session: AsyncSession):
    """Test inserting multiple run log records for different jobs returns unique ids."""
    record1 = await save_sfms_run_log(
        async_session,
        SFMSRunLogJobName.TEMPERATURE_INTERPOLATION,
        SFMSRunLogStatus.RUNNING,
        1,
    )
    record2 = await save_sfms_run_log(
        async_session,
        SFMSRunLogJobName.PRECIPITATION_INTERPOLATION,
        SFMSRunLogStatus.RUNNING,
        1,
    )

    await async_session.commit()

    assert record1 != record2

    result = await async_session.execute(select(SFMSRunLog))
    rows = result.scalars().all()
    assert len(rows) == 2
    job_names = {r.job_name for r in rows}
    assert job_names == {
        SFMSRunLogJobName.TEMPERATURE_INTERPOLATION,
        SFMSRunLogJobName.PRECIPITATION_INTERPOLATION,
    }


@pytest.fixture
def run_log_write_scope(monkeypatch, async_session: AsyncSession):
    """Make track_sfms_run's own write sessions use the test session."""

    @asynccontextmanager
    async def write_scope():
        yield async_session

    monkeypatch.setattr("wps_shared.db.crud.sfms_run.get_async_write_session_scope", write_scope)


@pytest.mark.anyio
async def test_track_sfms_run_success(async_session: AsyncSession, run_log_write_scope):
    """Test decorator records success when the wrapped function succeeds."""
    called = False

    @track_sfms_run(SFMSRunLogJobName.TEMPERATURE_INTERPOLATION, 1)
    async def my_job() -> None:
        nonlocal called
        called = True

    await my_job()

    assert called

    result = await async_session.execute(select(SFMSRunLog))
    row = result.scalar_one()
    assert row.job_name == SFMSRunLogJobName.TEMPERATURE_INTERPOLATION
    assert row.status == SFMSRunLogStatus.SUCCESS
    assert row.completed_at is not None


@pytest.mark.anyio
async def test_track_sfms_run_failure(async_session: AsyncSession, run_log_write_scope):
    """Test decorator records failure and re-raises when the wrapped function raises."""

    @track_sfms_run(SFMSRunLogJobName.PRECIPITATION_INTERPOLATION, 1)
    async def my_failing_job() -> None:
        raise RuntimeError("something went wrong")

    with pytest.raises(RuntimeError, match="something went wrong"):
        await my_failing_job()

    result = await async_session.execute(select(SFMSRunLog))
    row = result.scalar_one()
    assert row.job_name == SFMSRunLogJobName.PRECIPITATION_INTERPOLATION
    assert row.status == SFMSRunLogStatus.FAILED
    assert row.completed_at is not None


@pytest.mark.anyio
async def test_track_sfms_run_preserves_return_value(
    async_session: AsyncSession, run_log_write_scope
):
    """Test decorator passes through the return value of the wrapped function."""

    @track_sfms_run(SFMSRunLogJobName.TEMPERATURE_INTERPOLATION, 1)
    async def my_job() -> str:
        return "result"

    result = await my_job()
    assert result == "result"


@pytest.mark.anyio
async def test_track_sfms_run_preserves_function_name(async_session: AsyncSession):
    """Test decorator preserves the wrapped function's name via functools.wraps."""

    @track_sfms_run(SFMSRunLogJobName.TEMPERATURE_INTERPOLATION, 1)
    async def original_name() -> None:
        pass

    assert original_name.__name__ == "original_name"


@pytest.mark.anyio
async def test_get_sfms_insights_bounds_uses_successful_temperature_runs(
    async_session: AsyncSession,
):
    await async_session.execute(
        text(
            """INSERT INTO sfms_run (id, run_type, target_date, run_datetime, stations, cadence)
               VALUES
               (2, 'actual', '2026-04-01', '2026-04-01 20:00:00+00', ARRAY[1], 'daily'),
               (3, 'actual', '2026-09-30', '2026-09-30 20:00:00+00', ARRAY[1], 'daily'),
               (4, 'forecast', '2026-04-02', '2026-04-02 20:00:00+00', ARRAY[1], 'daily'),
               (5, 'actual', '2025-07-01', '2025-07-01 20:00:00+00', ARRAY[1], 'daily');"""
        )
    )
    await async_session.execute(
        text(
            """INSERT INTO sfms_run_log (job_name, status, sfms_run_id)
               VALUES
               ('temperature_interpolation', 'success', 2),
               ('temperature_interpolation', 'success', 3),
               ('fwi_calculation', 'failed', 3),
               ('temperature_interpolation', 'success', 4),
               ('temperature_interpolation', 'success', 5);"""
        )
    )

    rows = await get_sfms_insights_bounds(async_session)

    bounds_by_year_and_run_type = {
        (row.year, row.run_type.value): (row.minimum, row.maximum) for row in rows
    }
    assert bounds_by_year_and_run_type == {
        (2025, "actual"): (date(2025, 7, 1), date(2025, 7, 1)),
        (2026, "actual"): (date(2026, 4, 1), date(2026, 9, 30)),
        (2026, "forecast"): (date(2026, 4, 2), date(2026, 4, 2)),
    }


@pytest.mark.anyio
@pytest.mark.parametrize(
    "temperature_status", [SFMSRunLogStatus.FAILED, SFMSRunLogStatus.RUNNING, None]
)
async def test_get_sfms_insights_bounds_requires_successful_temperature(
    async_session: AsyncSession, temperature_status: SFMSRunLogStatus | None
):
    await save_sfms_run_log(
        async_session, SFMSRunLogJobName.FWI_CALCULATION, SFMSRunLogStatus.SUCCESS, 1
    )
    await save_sfms_run_log(
        async_session, SFMSRunLogJobName.RH_INTERPOLATION, SFMSRunLogStatus.SUCCESS, 1
    )
    if temperature_status is not None:
        await save_sfms_run_log(
            async_session, SFMSRunLogJobName.TEMPERATURE_INTERPOLATION, temperature_status, 1
        )

    assert await get_sfms_insights_bounds(async_session) == []


@pytest.mark.anyio
async def test_get_sfms_insights_bounds_without_run_logs(async_session: AsyncSession):
    assert await get_sfms_insights_bounds(async_session) == []


@pytest.mark.anyio
@pytest.mark.parametrize("cadence", list(SFMSRunCadence))
async def test_save_sfms_run_records_cadence(async_session: AsyncSession, cadence: SFMSRunCadence):
    run_id = await save_sfms_run(
        async_session, RunTypeEnum.actual, test_target_date, test_completed_at, [1], cadence=cadence
    )
    assert (await async_session.get(SFMSRun, run_id)).cadence == cadence.value


@pytest.mark.anyio
async def test_sfms_run_rejects_invalid_cadence(async_session: AsyncSession):
    with pytest.raises(IntegrityError):
        async with async_session.begin_nested():
            await async_session.execute(update(SFMSRun).values(cadence="weekly"))


@pytest.mark.anyio
async def test_hourly_and_unknown_runs_do_not_extend_daily_bounds(async_session: AsyncSession):
    for cadence, target_date in [
        (SFMSRunCadence.DAILY, date(2026, 2, 1)),
        (SFMSRunCadence.HOURLY, date(2026, 2, 1)),
        (SFMSRunCadence.HOURLY, date(2026, 2, 2)),
    ]:
        run_id = await save_sfms_run(
            async_session, RunTypeEnum.actual, target_date, test_completed_at, [1], cadence=cadence
        )
        await save_sfms_run_log(
            async_session,
            SFMSRunLogJobName.TEMPERATURE_INTERPOLATION,
            SFMSRunLogStatus.SUCCESS,
            run_id,
        )
    await async_session.execute(
        update(SFMSRun).where(SFMSRun.id == 1).values(cadence=None, target_date=date(2026, 2, 3))
    )
    await save_sfms_run_log(
        async_session, SFMSRunLogJobName.TEMPERATURE_INTERPOLATION, SFMSRunLogStatus.SUCCESS, 1
    )

    rows = await get_sfms_insights_bounds(async_session)
    assert len(rows) == 1
    assert rows[0].minimum == rows[0].maximum == date(2026, 2, 1)


@pytest.mark.anyio
async def test_sfms_run_cadence_migration(async_session: AsyncSession):
    migration_path = (
        Path(__file__).parents[6] / "wps-api/alembic/versions/3a2e81d94c60_add_sfms_run_cadence.py"
    )
    migration = run_path(str(migration_path))

    def migrate(connection, direction):
        with Operations.context(MigrationContext.configure(connection)):
            migration[direction]()

    connection = await async_session.connection()
    await connection.run_sync(migrate, "downgrade")
    cases = [
        ("actual", ["foliar_moisture_content"], "daily"),
        ("actual", ["fwi_calculation"], "daily"),
        ("forecast", [], "daily"),
        ("actual", ["hourly_ffmc_calculation"], "hourly"),
        ("actual", ["temperature_interpolation"], None),
        ("actual", [], None),
        ("actual", ["foliar_moisture_content", "hourly_fwi_calculation"], None),
        ("forecast", ["hourly_ffmc_interpolation"], None),
    ]
    for run_id, (run_type, jobs, _) in enumerate(cases, start=2):
        await async_session.execute(
            text("""INSERT INTO sfms_run (id, run_type, target_date, run_datetime, stations)
                    VALUES (:id, :run_type, '2026-02-01', '2026-02-01 20:00:00+00', ARRAY[1])"""),
            {"id": run_id, "run_type": run_type},
        )
        for job in jobs:
            await save_sfms_run_log(async_session, job, SFMSRunLogStatus.FAILED, run_id)

    await connection.run_sync(migrate, "upgrade")
    rows = await async_session.execute(text("SELECT cadence FROM sfms_run ORDER BY id"))
    assert rows.scalars().all() == [None, *(expected for _, _, expected in cases)]

    await connection.run_sync(migrate, "downgrade")
    columns = await async_session.execute(
        text("""SELECT column_name FROM information_schema.columns
                WHERE table_schema = 'public' AND table_name = 'sfms_run'""")
    )
    assert "cadence" not in columns.scalars().all()
