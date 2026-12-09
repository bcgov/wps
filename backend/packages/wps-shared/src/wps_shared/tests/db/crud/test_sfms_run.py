from contextlib import asynccontextmanager
from datetime import date, datetime, timezone

import pytest
from sqlalchemy import insert, text, update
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
    SFMSRunLog,
    SFMSRunLogJobName,
    SFMSRunLogStatus,
)
from wps_shared.sfms.cadence import DAILY_CADENCE, HOURLY_CADENCE, Cadence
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
@pytest.mark.parametrize("cadence", [DAILY_CADENCE, HOURLY_CADENCE])
async def test_save_sfms_run_records_cadence(async_session: AsyncSession, cadence: Cadence):
    run_id = await save_sfms_run(
        async_session, RunTypeEnum.actual, test_target_date, test_completed_at, [1], cadence=cadence
    )
    assert (await async_session.get(SFMSRun, run_id)).cadence == cadence.name


@pytest.mark.anyio
async def test_sfms_run_rejects_invalid_cadence(async_session: AsyncSession):
    statement = update(SFMSRun).values(cadence="weekly")
    with pytest.raises(IntegrityError):
        await async_session.execute(statement)


@pytest.mark.anyio
@pytest.mark.parametrize("cadence_values", [{}, {"cadence": None}])
async def test_sfms_run_accepts_unknown_cadence(
    async_session: AsyncSession, cadence_values: dict[str, None]
):
    statement = (
        insert(SFMSRun)
        .values(
            run_type=RunTypeEnum.actual,
            target_date=test_target_date,
            run_datetime=test_completed_at,
            stations=[1],
            **cadence_values,
        )
        .returning(SFMSRun.id)
    )
    result = await async_session.execute(statement)
    run = await async_session.get(SFMSRun, result.scalar_one())
    assert run.cadence is None


@pytest.mark.anyio
async def test_hourly_and_unknown_runs_do_not_extend_daily_bounds(async_session: AsyncSession):
    for cadence, target_date in [
        (DAILY_CADENCE, date(2026, 2, 2)),
        (HOURLY_CADENCE, date(2026, 2, 1)),
        (HOURLY_CADENCE, date(2026, 2, 3)),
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
        update(SFMSRun).where(SFMSRun.id == 1).values(cadence=None, target_date=date(2026, 2, 4))
    )
    await save_sfms_run_log(
        async_session, SFMSRunLogJobName.TEMPERATURE_INTERPOLATION, SFMSRunLogStatus.SUCCESS, 1
    )
    rows = await get_sfms_insights_bounds(async_session)
    assert len(rows) == 1
    assert rows[0].minimum == rows[0].maximum == date(2026, 2, 2)
