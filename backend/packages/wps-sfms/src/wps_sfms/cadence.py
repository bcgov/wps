"""How often a raster is produced, and when its steps fall."""

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta


@dataclass(frozen=True)
class Cadence:
    """A raster's time step, and when steps fall."""

    name: str
    step: timedelta
    anchor: time
    """The UTC time of day steps are counted from: daily steps fall at it, hourly on every hour."""

    def step_for(self, day: date) -> datetime:
        """The step for ``day``: 20:00 UTC that day for daily, midnight for hourly."""
        return datetime.combine(day, self.anchor, tzinfo=UTC)

    def step_at(self, when: datetime) -> datetime:
        """
        The step in effect at ``when``, the latest at or before it: for daily, that day's
        20:00 UTC once it's passed and the day before's until then; for hourly, the start of the
        hour.
        """
        # steps fall every `step` from the day's anchored one, before or after `when`
        past_step = (when - self.step_for(when.date())) % self.step
        return when - past_step

    def previous(self, when: datetime) -> datetime:
        """The step before ``when``: yesterday for daily, the last hour for hourly."""
        return when - self.step


DAILY_CADENCE = Cadence(
    "daily",
    step=timedelta(days=1),
    anchor=time(20),
)
HOURLY_CADENCE = Cadence(
    "hourly",
    step=timedelta(hours=1),
    anchor=time(0),
)
