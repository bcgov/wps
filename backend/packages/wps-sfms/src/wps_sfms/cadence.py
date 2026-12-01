"""How often a raster is produced: its time step, and so how its object key is dated."""

from dataclasses import dataclass
from datetime import datetime, timedelta


@dataclass(frozen=True)
class Cadence:
    """A raster's time step, which sets the folder and file name stamp of its key."""

    name: str
    step: timedelta
    folder_format: str
    stamp_format: str

    def previous(self, when: datetime) -> datetime:
        """The step before ``when``: yesterday for daily, the last hour for hourly."""
        return when - self.step

    def raster_path(self, when: datetime, name: str) -> str:
        """Path of the ``name`` raster for ``when``, e.g. ``2024/04/15/ffmc_20240415.tif``."""
        return f"{when.strftime(self.folder_format)}/{name}_{when.strftime(self.stamp_format)}.tif"


DAILY = Cadence("daily", timedelta(days=1), folder_format="%Y/%m/%d", stamp_format="%Y%m%d")
HOURLY = Cadence(
    "hourly", timedelta(hours=1), folder_format="hourly/%Y/%m/%d/%H", stamp_format="%Y%m%d%H"
)
