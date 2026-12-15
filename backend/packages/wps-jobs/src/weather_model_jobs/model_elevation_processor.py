"""Store model surface elevations for Morecast weather stations."""

import logging
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from time import perf_counter

from weather_model_jobs.model_elevation_sampler import ModelElevationSampler
from wps_shared.chatops_notification import send_chatops_notification
from wps_shared.db.crud.weather_models import (
    get_model_runs_pending_elevation,
    store_model_station_elevations,
)
from wps_shared.db.database import get_write_session_scope
from wps_shared.schemas.stations import WeatherStation
from wps_shared.utils.time import get_utc_now
from wps_shared.weather_models import ModelEnum

logger = logging.getLogger(__name__)


class ModelElevationProcessor:
    """Store model surface elevations at weather station locations.

    Use the same grid cells as weather forecasts and extend intervals when sampled
    station elevations match. Readers look up elevations by model initialization.
    """

    def __init__(self, stations: list[WeatherStation]) -> None:
        self.stations = stations

    def process(self, model_type: ModelEnum) -> None:
        """Download and store model surface elevations for stations with forecasts.

        Retry recent complete runs newer than the latest stored model sample.
        Finish elevation attempts before interpolation starts. Each run commits in its
        own session so a failed write cannot roll back weather data. Downloads and
        sampling happen outside database sessions. Surface files are temporary.
        """
        if model_type == ModelEnum.NAM or not self.stations:
            return
        try:
            # use the write database so newly committed runs are available immediately
            with get_write_session_scope() as session:
                # limit retries so expired source files aren't requested indefinitely
                runs = get_model_runs_pending_elevation(
                    session, model_type, get_utc_now() - timedelta(hours=24)
                )
            if not runs:
                logger.debug("No eligible runs for station elevations model=%s", model_type.value)
                return
            with tempfile.TemporaryDirectory(prefix="wps-station-elevation-") as directory:
                elevation_sampler = ModelElevationSampler(Path(directory))
                for prediction_model_id, model_run_timestamp in runs:
                    try:
                        self.process_run(
                            prediction_model_id,
                            model_run_timestamp,
                            model_type.value,
                            elevation_sampler,
                        )
                    except Exception as error:
                        self._report_failure(
                            f"Station elevation processing failed model={model_type.value} "
                            f"initialization={model_run_timestamp.isoformat()}",
                            error,
                        )
        except Exception as error:
            self._report_failure(
                f"Station elevation processing failed model={model_type.value}", error
            )

    def process_run(
        self,
        prediction_model_id: int,
        model_run_timestamp: datetime,
        model: str,
        elevation_sampler: ModelElevationSampler,
    ) -> None:
        """Sample all supplied stations and update their model elevation intervals.

        A partial successful result is sufficient to advance the model sample timestamp.
        Missing stations and older historical gaps do not trigger further attempts.
        """
        started = perf_counter()
        logger.info(
            "Processing station elevations model=%s initialization=%s pending=%s",
            model,
            model_run_timestamp.isoformat(),
            len(self.stations),
        )
        elevations = elevation_sampler.download_and_sample(
            model, model_run_timestamp, self.stations
        )
        with get_write_session_scope() as session:
            store_model_station_elevations(
                session, prediction_model_id, model_run_timestamp, elevations
            )

        missing_sample_codes = sorted(
            station.code for station in self.stations if elevations.get(station.code) is None
        )
        unavailable_count = len(missing_sample_codes)
        logger.info(
            "Station elevations processed model=%s initialization=%s "
            "sampled=%s unavailable=%s elapsed_seconds=%.2f",
            model,
            model_run_timestamp.isoformat(),
            len(self.stations) - unavailable_count,
            unavailable_count,
            perf_counter() - started,
        )
        if missing_sample_codes:
            logger.warning(
                "Model elevation samples unavailable model=%s initialization=%s station_codes=%s",
                model,
                model_run_timestamp.isoformat(),
                missing_sample_codes,
            )

    def _report_failure(self, message: str, error: Exception) -> None:
        """Report elevation failures without preventing forecast interpolation."""
        logger.exception(message)
        try:
            send_chatops_notification(
                f"{message}. Forecast interpolation will continue.", error, severity="warning"
            )
        except Exception:
            logger.exception("Failed to send station elevation ChatOps notification")
