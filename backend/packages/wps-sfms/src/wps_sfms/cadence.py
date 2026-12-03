"""How often a raster is produced: when its steps fall, and so how its object key is dated."""

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta


@dataclass(frozen=True)
class Cadence:
    """A raster's time step: when steps fall, and the folder and file name stamp of their keys."""

    name: str
    step: timedelta
    anchor: time
    """The UTC time of day steps are counted from: daily steps fall at it, hourly on every hour."""
    folder_format: str
    stamp_format: str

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

    def raster_path(self, when: datetime, name: str) -> str:
        """Path of the ``name`` raster for ``when``, e.g. ``2024/04/15/ffmc_20240415.tif``."""
        return f"{when.strftime(self.folder_format)}/{name}_{when.strftime(self.stamp_format)}.tif"


DAILY_CADENCE = Cadence(
    "daily",
    step=timedelta(days=1),
    anchor=time(20),
    folder_format="%Y/%m/%d",
    stamp_format="%Y%m%d",
)
HOURLY_CADENCE = Cadence(
    "hourly",
    step=timedelta(hours=1),
    anchor=time(0),
    folder_format="hourly/%Y/%m/%d/%H",
    stamp_format="%Y%m%d%H",
)
