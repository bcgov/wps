"""The danger rating step: station danger ratings interpolated onto the fuel grid."""

import logging
from collections.abc import Sequence

from wps_shared.chatops_notification import send_chatops_notification
from wps_shared.db.models.sfms_run import SFMSRunLogJobName
from wps_shared.schemas.sfms import SFMSStationWeather
from wps_shared.sfms.raster_addresser import S3Key

from wps_sfms.interpolation.field import build_danger_rating_field
from wps_sfms.processors.danger_rating import DangerRatingInterpolator
from wps_sfms.run_context import SFMSRunContext

logger = logging.getLogger(__name__)


async def interpolate_danger_rating(
    run_context: SFMSRunContext, station_weather: Sequence[SFMSStationWeather]
) -> S3Key | None:
    """
    Interpolate the stations' danger ratings. Nothing reads it, so when no station has one it's
    reported to chatops and the run carries on without it.

    :param run_context: The run
    :param station_weather: The step's station observations, some with a danger rating
    :return: Key of the danger rating raster, or None when no station has a danger rating
    """
    field = build_danger_rating_field(station_weather)
    if field.values.size == 0:
        message = (
            f"Could not generate SFMS danger rating raster for "
            f"{run_context.run_type.value} {run_context.target_datetime.date()}"
        )
        reason = ValueError("No stations have a danger rating")
        logger.warning("%s: %s", message, reason)
        send_chatops_notification(message, reason, severity="warning")
        return None

    addresser = run_context.raster_addresser
    output_key = addresser.get_danger_rating_key(run_context.target_datetime, run_context.run_type)
    processor = DangerRatingInterpolator(addresser.get_mask_key(), field)
    await run_context.track(
        SFMSRunLogJobName.DANGER_RATING_INTERPOLATION,
        lambda: processor.process(
            run_context.s3_client, run_context.base_fuel_raster_path, output_key
        ),
    )
    run_context.manifest.record_danger_rating_raster(output_key)
    return output_key
