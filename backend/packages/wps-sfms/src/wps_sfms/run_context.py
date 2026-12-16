"""The context every step of one SFMS run shares.

An application of the Context Object pattern: the per-run state each step needs is bundled into
one object passed explicitly to every step, instead of being threaded through each step's
signature or reached through globals. Rasters one step hands another are passed as arguments, not
stored on the context, so steps don't depend on each other through it.
"""

import logging
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, TypeVar

from wps_shared.chatops_notification import send_chatops_notification
from wps_shared.db.crud.sfms_run import track_sfms_run
from wps_shared.db.models.fuel_type_raster import FuelTypeRaster
from wps_shared.db.models.sfms_run import SFMSRunLogJobName
from wps_shared.sfms.raster_addresser import (
    GDALPath,
)
from wps_shared.sfms.cadence import Cadence
from wps_shared.utils.s3_client import S3Client

from wps_sfms.run_manifest import SFMSRunManifest
from wps_sfms.sfmsng_raster_addresser import SFMSNGRasterAddresser

if TYPE_CHECKING:
    from wps_sfms.raster_graph.graph import Target

logger = logging.getLogger(__name__)

T = TypeVar("T")


@dataclass(frozen=True)
class SFMSRunContext:
    """What one SFMS run shares: the target it produces, the manifest its inputs and outputs
    are traced in, the committed run its jobs are tracked against, the base fuel grid, and the
    clients they read and write with."""

    target: "Target"
    sfms_run_id: int
    manifest: SFMSRunManifest
    s3_client: S3Client
    raster_addresser: SFMSNGRasterAddresser
    fuel_type_raster: FuelTypeRaster

    @property
    def base_fuel_raster_path(self) -> GDALPath:
        """The base fuel grid every step grids its rasters to."""
        return self.raster_addresser.gdal_path(self.fuel_type_raster.object_store_path)

    @classmethod
    def start(
        cls,
        target: "Target",
        sfms_run_id: int,
        run_datetime: datetime,
        s3_client: S3Client,
        raster_addresser: SFMSNGRasterAddresser,
        *,
        fuel_type_raster: FuelTypeRaster,
        station_codes: Iterable[int],
    ) -> "SFMSRunContext":
        """
        Start a run, creating the manifest its inputs and outputs will be traced in.

        :param target: What the run produces
        :param sfms_run_id: The run's committed ``sfms_run`` row, its jobs are logged against
        :param run_datetime: When the run was saved, as its ``sfms_run`` row records it, so the
            manifest and that row can be joined on it
        :param s3_client: Client the run reads and writes rasters with
        :param raster_addresser: Addresser naming the run's raster keys
        :param fuel_type_raster: Base fuel grid selected for the run's year, which every step
            grids its rasters to
        :param station_codes: Stations the run interpolates from, as its ``sfms_run`` row records
        :return: The run's context
        """
        manifest = SFMSRunManifest(
            raster_addresser,
            sfms_run_id=sfms_run_id,
            run_type=target.run_type,
            for_date=target.target_datetime.date(),
            run_datetime=run_datetime,
        )
        manifest.record_station_codes(station_codes)
        manifest.record_base_fuel_raster(
            raster_addresser.gdal_path(fuel_type_raster.object_store_path)
        )
        return cls(
            target=target,
            sfms_run_id=sfms_run_id,
            manifest=manifest,
            s3_client=s3_client,
            raster_addresser=raster_addresser,
            fuel_type_raster=fuel_type_raster,
        )

    def __post_init__(self):
        # a manifest that describes another run's date or type could never be joined to this one
        if self.manifest.run_type != self.target.run_type:
            raise ValueError("the manifest must describe this run type")
        if self.manifest.for_date != self.target.target_datetime.date():
            raise ValueError("the manifest must describe this target date")

    async def track(self, job_name: SFMSRunLogJobName, action: Callable[[], Awaitable[T]]) -> T:
        """
        Run an action as a tracked job of this run, recording any failure as the manifest's
        failed step.

        :param job_name: Job the action is logged under in ``sfms_run_log``, and its failure
            recorded under in the manifest
        :param action: The job's work
        :return: The action's result
        """

        @track_sfms_run(job_name, self.sfms_run_id)
        async def _tracked() -> T:
            return await action()

        try:
            return await _tracked()
        except Exception as error:
            self.manifest.record_failure(job_name.value, error)
            raise

    async def write_manifest(
        self, cadence: Cadence, error: Exception | None = None, failed_step: str = ""
    ) -> None:
        """
        Upload the manifest tracing this run's inputs and outputs.

        The upload never raises: a run whose rasters were written doesn't fail over its trace,
        and a failed run's own error isn't masked. A failed upload is logged and reported to
        chatops instead.

        :param cadence: The cadence of the graph that ran it, which sets the manifest's folder
        :param error: The error the run failed with, if it failed
        :param failed_step: What the error is recorded as failing, unless a failure already is
        """
        if error is not None:
            self.manifest.record_failure(failed_step, error)
        try:
            await self.manifest.write(self.s3_client, cadence)
        except Exception as upload_error:
            message = (
                f"Failed to write SFMS run manifest for {self.target.run_type.value} "
                f"{self.target.target_datetime.date()}"
            )
            logger.exception(message)
            send_chatops_notification(message, upload_error)
