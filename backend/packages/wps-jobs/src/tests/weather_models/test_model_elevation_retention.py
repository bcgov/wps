"""Elevation retention is independent of raw prediction retention."""

from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, Mock

import pytest
from weather_model_jobs import common_model_fetchers as retention


@pytest.mark.parametrize("configured_days", [None, "30"])
def test_elevation_retention_uses_independent_cutoff(
    monkeypatch: pytest.MonkeyPatch,
    configured_days: str | None,
) -> None:
    now = datetime(2026, 12, 1, tzinfo=timezone.utc)
    session = MagicMock()
    monkeypatch.setattr(
        retention.wps_shared.db.database, "get_write_session_scope", lambda: nullcontext(session)
    )
    monkeypatch.setattr(retention.time_utils, "get_utc_now", lambda: now)

    def setting(key: str, default: int | None = None) -> str | int | None:
        if key == "DATA_RETENTION_THRESHOLD":
            return "7"
        assert key == "MODEL_ELEVATION_RETENTION_DAYS"
        return configured_days if configured_days is not None else default

    monkeypatch.setattr(retention.config, "get", setting)
    raw_delete = Mock()
    elevation_delete = Mock()
    monkeypatch.setattr(retention, "delete_model_run_predictions", raw_delete)
    monkeypatch.setattr(retention, "delete_model_run_station_elevations", elevation_delete)
    retention.apply_data_retention_policy()
    raw_delete.assert_called_once_with(session, now - timedelta(days=7))
    elevation_delete.assert_called_once_with(
        session, now - timedelta(days=int(configured_days or 365))
    )
