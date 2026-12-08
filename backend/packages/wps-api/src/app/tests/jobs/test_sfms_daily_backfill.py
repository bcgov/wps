"""Unit tests for SFMS daily date-range backfill."""

from datetime import date, datetime, timezone
from unittest.mock import AsyncMock

import pytest
from pytest_mock import MockerFixture

from app.jobs.sfms_daily_backfill import (
    actual_target_datetime,
    build_arg_parser,
    iter_dates,
    run_sfms_daily_backfill,
)

MODULE_PATH = "app.jobs.sfms_daily_backfill"


def test_iter_dates_includes_start_and_end_dates():
    result = list(iter_dates(date(2026, 6, 25), date(2026, 6, 27)))

    assert result == [date(2026, 6, 25), date(2026, 6, 26), date(2026, 6, 27)]


def test_iter_dates_rejects_end_date_before_start_date():
    with pytest.raises(ValueError, match="end date"):
        list(iter_dates(date(2026, 6, 27), date(2026, 6, 25)))


def test_actual_target_datetime_uses_midnight_utc():
    result = actual_target_datetime(date(2026, 6, 25))

    assert result == datetime(2026, 6, 25, tzinfo=timezone.utc)


@pytest.mark.anyio
async def test_run_sfms_daily_backfill_runs_actuals_for_each_date(mocker: MockerFixture):
    mock_actuals = mocker.patch(f"{MODULE_PATH}.run_sfms_daily_actuals", new_callable=AsyncMock)

    await run_sfms_daily_backfill(date(2026, 6, 25), date(2026, 6, 26))

    assert [call.args[0] for call in mock_actuals.call_args_list] == [
        datetime(2026, 6, 25, tzinfo=timezone.utc),
        datetime(2026, 6, 26, tzinfo=timezone.utc),
    ]


@pytest.mark.anyio
async def test_run_sfms_daily_backfill_can_continue_after_error(mocker: MockerFixture):
    mock_actuals = mocker.patch(
        f"{MODULE_PATH}.run_sfms_daily_actuals",
        new_callable=AsyncMock,
        side_effect=[RuntimeError("first failed"), None],
    )

    with pytest.raises(RuntimeError, match="completed with failures"):
        await run_sfms_daily_backfill(
            date(2026, 6, 25),
            date(2026, 6, 26),
            continue_on_error=True,
        )

    assert mock_actuals.await_count == 2


@pytest.mark.anyio
@pytest.mark.parametrize("reset_fwi", [True, False], ids=["reset", "no reset"])
async def test_run_sfms_daily_backfill_resets_fwi_on_the_start_date_only(
    mocker: MockerFixture, reset_fwi: bool
):
    mock_actuals = mocker.patch(
        f"{MODULE_PATH}.run_sfms_daily_actuals", new_callable=AsyncMock, return_value=True
    )

    await run_sfms_daily_backfill(date(2026, 8, 15), date(2026, 8, 17), reset_fwi=reset_fwi)

    assert [call.kwargs["reset_fwi"] for call in mock_actuals.call_args_list] == [
        reset_fwi,
        False,
        False,
    ]


@pytest.mark.anyio
async def test_run_sfms_daily_backfill_fails_at_a_date_whose_fwi_was_skipped(
    mocker: MockerFixture,
):
    mock_actuals = mocker.patch(
        f"{MODULE_PATH}.run_sfms_daily_actuals",
        new_callable=AsyncMock,
        side_effect=[True, False, True],
    )

    start, end = date(2026, 8, 15), date(2026, 8, 17)

    with pytest.raises(RuntimeError, match="FWI was skipped"):
        await run_sfms_daily_backfill(start, end)

    # later dates would calculate forward from the missing one
    assert mock_actuals.await_count == 2


@pytest.mark.anyio
async def test_run_sfms_daily_backfill_reports_a_skipped_fwi_when_continuing(
    mocker: MockerFixture,
):
    mocker.patch(
        f"{MODULE_PATH}.run_sfms_daily_actuals",
        new_callable=AsyncMock,
        side_effect=[True, False, True],
    )

    start, end = date(2026, 8, 15), date(2026, 8, 17)

    with pytest.raises(RuntimeError, match="2026-08-16: FWI was skipped"):
        await run_sfms_daily_backfill(start, end, continue_on_error=True)


def test_reset_fwi_is_off_unless_asked_for():
    parser = build_arg_parser()
    dates = ["--start-date", "2026-08-15", "--end-date", "2026-11-30"]

    assert parser.parse_args(dates).reset_fwi is False
    assert parser.parse_args([*dates, "--reset-fwi"]).reset_fwi is True
