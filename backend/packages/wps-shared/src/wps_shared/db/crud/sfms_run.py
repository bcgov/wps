"""CRUD operations for SFMS run log."""

import functools
import logging
from datetime import date, datetime
from typing import List

from sqlalchemy import extract, func, insert, select
from sqlalchemy.ext.asyncio import AsyncSession

from wps_shared.db.database import get_async_write_session_scope
from wps_shared.db.models.auto_spatial_advisory import RunTypeEnum
from wps_shared.db.models.sfms_run import (
    SFMSRun,
    SFMSRunLog,
    SFMSRunLogJobName,
    SFMSRunLogStatus,
)
from wps_shared.schemas.sfms import SFMSRunBounds
from wps_shared.sfms.cadence import DAILY_CADENCE, Cadence
from wps_shared.utils.time import get_utc_now

logger = logging.getLogger(__name__)


async def save_sfms_run_log(
    session: AsyncSession,
    job_name: str,
    status: SFMSRunLogStatus,
    sfms_run_id: int,
) -> int:
    """Insert an SFMSRunLog row and return its id.

    :param session: An async database session.
    :param record: The SFMSRunLog record to insert.
    :return: The id of the newly inserted row.
    """
    stmt = (
        insert(SFMSRunLog)
        .values(job_name=job_name, status=status, sfms_run_id=sfms_run_id)
        .returning(SFMSRunLog.id)
    )
    result = await session.execute(stmt)
    return result.scalar()


async def update_sfms_run_log(
    session: AsyncSession, log_id: int, status: SFMSRunLogStatus, completed_at: datetime
):
    """Update status and completed_at for an existing SFMSRunLog row.

    :param session: An async database session.
    :param log_id: The id of the row to update.
    :param status: The new status value.
    :param completed_at: The completion timestamp.
    """
    record = await session.get(SFMSRunLog, log_id)
    record.status = status
    record.completed_at = completed_at


def track_sfms_run(job_name: SFMSRunLogJobName, sfms_run_id: int):
    """Decorator that logs an sfms_run_log entry around an async function.

    Each write commits in its own session, so the RUNNING row, and the SUCCESS or FAILED status it
    ends with, persist whatever happens to the work around the job.

    :param job_name: Name to record in the run log.
    :param sfms_run_id: The committed sfms_run row the job belongs to.

    Usage::

        @track_sfms_run(SFMSRunLogJobName.TEMPERATURE_INTERPOLATION, sfms_run_id)
        async def run_temperature() -> None:
            ...
    """

    async def set_status(log_id: int, status: SFMSRunLogStatus) -> None:
        async with get_async_write_session_scope() as session:
            await update_sfms_run_log(session, log_id, status=status, completed_at=get_utc_now())

    def decorator(fn):
        @functools.wraps(fn)
        async def wrapper(*args, **kwargs):
            async with get_async_write_session_scope() as session:
                log_id = await save_sfms_run_log(
                    session, job_name, SFMSRunLogStatus.RUNNING, sfms_run_id
                )

            try:
                # Calculate execution time
                start_exec = get_utc_now()
                result = await fn(*args, **kwargs)
                execution_time = get_utc_now() - start_exec
                hours, remainder = divmod(execution_time.seconds, 3600)
                minutes, seconds = divmod(remainder, 60)
                logger.info(
                    "%s completed successfully -- time elapsed %d hours, %d minutes, %.2f seconds",
                    job_name.value,
                    hours,
                    minutes,
                    seconds,
                )
                await set_status(log_id, SFMSRunLogStatus.SUCCESS)
                return result
            except Exception:
                logger.exception("%s failed", job_name.value)
                try:
                    await set_status(log_id, SFMSRunLogStatus.FAILED)
                except Exception:
                    logger.exception(
                        "Failed to update run log for %s after job failure", job_name.value
                    )
                raise

        return wrapper

    return decorator


async def save_sfms_run(
    session: AsyncSession,
    run_type: RunTypeEnum,
    target_date: date,
    run_datetime: datetime,
    stations: List[int],
    *,
    cadence: Cadence,
) -> int:
    """Insert an SFMSRun row and return its id.

    :param session: An async database session.
    :param run_type: The run type, forecast or actual.
    :param target_date: The target date of the sfms run.
    :param run_date: The actual run date and time of the sfms run.
    :param stations: The list of stations used for the sfms run.
    :param cadence: Whether the run produces daily or hourly rasters.
    :return: The id of the newly inserted row.
    """
    stmt = (
        insert(SFMSRun)
        .values(
            run_type=run_type,
            target_date=target_date,
            run_datetime=run_datetime,
            stations=stations,
            cadence=cadence.name,
        )
        .returning(SFMSRun.id)
    )
    result = await session.execute(stmt)
    return result.scalar()


async def get_sfms_insights_bounds(session: AsyncSession) -> list[SFMSRunBounds]:
    """Return daily SFMS Insights bounds using successful temperature interpolation."""
    stmt = (
        select(
            extract("YEAR", SFMSRun.target_date).label("year"),
            SFMSRun.run_type,
            func.min(SFMSRun.target_date).label("minimum"),
            func.max(SFMSRun.target_date).label("maximum"),
        )
        .join(SFMSRunLog, SFMSRunLog.sfms_run_id == SFMSRun.id)
        .where(
            SFMSRun.cadence == DAILY_CADENCE.name,
            SFMSRunLog.job_name == SFMSRunLogJobName.TEMPERATURE_INTERPOLATION.value,
            SFMSRunLog.status == SFMSRunLogStatus.SUCCESS.value,
        )
        .group_by(extract("YEAR", SFMSRun.target_date), SFMSRun.run_type)
        .order_by("year")
    )
    result = await session.execute(stmt)
    return [SFMSRunBounds.model_validate(row) for row in result.mappings().all()]
