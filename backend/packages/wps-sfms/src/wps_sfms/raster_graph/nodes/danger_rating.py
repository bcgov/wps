"""The danger rating node: station danger ratings interpolated onto the fuel grid."""

import logging
from collections.abc import Sequence

from wps_shared.chatops_notification import send_chatops_notification
from wps_shared.db.models.sfms_run import SFMSRunLogJobName
from wps_shared.schemas.sfms import SFMSStationWeather
from wps_shared.sfms.raster_addresser import S3Key

from wps_sfms.interpolation.field import build_danger_rating_field
from wps_sfms.processors.danger_rating import DangerRatingInterpolator
from wps_sfms.raster_graph.node import Node, Produced
from wps_sfms.rasters import DerivedRaster, RasterKeys, RasterPaths
from wps_sfms.run_context import SFMSRunContext

logger = logging.getLogger(__name__)


class DangerRating(Node):
    """Danger rating interpolated from the stations that have one."""

    name = "danger_rating"
    writes = (DerivedRaster.DANGER_RATING,)
    job_names = (SFMSRunLogJobName.DANGER_RATING_INTERPOLATION,)

    async def produce(
        self,
        run_context: SFMSRunContext,
        reads: RasterPaths,
        writes: RasterKeys,
        station_weather: Sequence[SFMSStationWeather],
    ) -> Produced:
        key = await interpolate_danger_rating(
            run_context, station_weather, writes[DerivedRaster.DANGER_RATING]
        )
        # None when no station has a danger rating, which has already been reported
        return Produced(written={} if key is None else {DerivedRaster.DANGER_RATING: key})


async def interpolate_danger_rating(
    run_context: SFMSRunContext,
    station_weather: Sequence[SFMSStationWeather],
    output_key: S3Key,
) -> S3Key | None:
    """
    Publish the station danger rating raster.

    :param run_context: The run's run_context
    :param station_weather: The run's station weather, some with a danger rating
    :param output_key: Key the raster is written to
    :return: Key of the raster, or None when no station has a danger rating
    """
    field = build_danger_rating_field(station_weather)
    if field.values.size == 0:
        message = (
            f"Could not generate SFMS danger rating raster for "
            f"{run_context.target.run_type.value} {run_context.target.target_datetime.date()}"
        )
        reason = ValueError("No stations have a danger rating")
        logger.warning("%s: %s", message, reason)
        send_chatops_notification(message, reason, severity="warning")
        return None

    mask_path = run_context.raster_addresser.get_mask_key()
    processor = DangerRatingInterpolator(mask_path, field)

    async def _interpolate() -> None:
        await processor.process(
            run_context.s3_client,
            run_context.base_fuel_raster_path,
            output_key,
        )

    await run_context.track(SFMSRunLogJobName.DANGER_RATING_INTERPOLATION, _interpolate)
    return output_key
