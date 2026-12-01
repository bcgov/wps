"""Store model surface elevations for Morecast weather stations."""

import logging
import tempfile
from datetime import timedelta
from pathlib import Path
from time import perf_counter

from sqlalchemy.orm import Session
from weather_model_jobs.model_elevation_sampler import ModelElevationSampler
from wps_shared.chatops_notification import send_chatops_notification
from wps_shared.db.crud.weather_models import (
    get_model_run_elevation_station_codes,
    get_model_run_station_codes,
    get_model_runs_pending_elevation,
    store_model_run_station_elevations,
)
from wps_shared.db.models.weather_models import PredictionModelRunTimestamp
from wps_shared.schemas.stations import WeatherStation
from wps_shared.utils.time import get_utc_now
from wps_shared.weather_models import ModelEnum

logger = logging.getLogger(__name__)


class ModelElevationProcessor:
    """Store model surface elevations at weather station locations.

    Use the same grid cells as the weather forecasts, and save one elevation in metres per station
    and model run. All forecast hours share that value.
    """

    def __init__(self, session: Session, stations: list[WeatherStation]) -> None:
        self.session = session
        self.stations = stations

    def process(self, model_type: ModelEnum) -> None:
        """Download and store model surface elevations for stations with forecasts.

        Retry recent complete runs until elevation processing succeeds.
        Keep saved elevations and sample only missing stations. Surface files are temporary.
        """
        if model_type == ModelEnum.NAM:
            return
        # limit retries to recent runs so expired source files aren't requested indefinitely
        runs = get_model_runs_pending_elevation(
            self.session, model_type, get_utc_now() - timedelta(hours=24)
        )
        if not runs:
            logger.debug("No eligible runs for station elevations model=%s", model_type.value)
            return
        with tempfile.TemporaryDirectory(prefix="wps-station-elevation-") as directory:
            elevation_sampler = ModelElevationSampler(Path(directory))
            for run in runs:
                # a failed flush can expire ORM attributes needed for the error context
                model_run_timestamp = run.prediction_run_timestamp.isoformat()
                try:
                    with self.session.begin_nested():
                        self.process_run(run, model_type.value, elevation_sampler)
                        run.elevation_processed = True
                        self.session.flush()
                except Exception as error:
                    logger.exception(
                        "Station elevation processing failed model=%s initialization=%s",
                        model_type.value,
                        model_run_timestamp,
                    )
                    try:
                        send_chatops_notification(
                            f"Station elevation processing failed for {model_type.value} "
                            f"initialization {model_run_timestamp}. "
                            "Forecast interpolation will continue.",
                            error,
                            severity="warning",
                        )
                    except Exception:
                        logger.exception("Failed to send station elevation ChatOps notification")

    def process_run(
        self, run: PredictionModelRunTimestamp, model: str, elevation_sampler: ModelElevationSampler
    ) -> None:
        """Store missing model elevations for stations with predictions in this run.

        Keep existing entries and skip unavailable elevations. Missing station
        metadata or failed downloads and samples shouldn't block the forecast interpolation.
        """
        model_run_timestamp = run.prediction_run_timestamp.isoformat()
        station_codes = get_model_run_station_codes(self.session, run.id)
        existing_codes = get_model_run_elevation_station_codes(self.session, run.id)
        missing = station_codes - existing_codes
        if not missing:
            logger.debug(
                "Skipping station elevations model=%s initialization=%s: no missing assignments",
                model,
                model_run_timestamp,
            )
            return
        started = perf_counter()
        logger.info(
            "Processing station elevations model=%s initialization=%s pending=%s existing=%s",
            model,
            model_run_timestamp,
            len(missing),
            len(station_codes) - len(missing),
        )
        stations = [station for station in self.stations if station.code in missing]
        elevations = (
            elevation_sampler.download_and_sample(model, run.prediction_run_timestamp, stations)
            if stations
            else {}
        )
        store_model_run_station_elevations(self.session, run.id, missing, elevations)

        matched_codes = {station.code for station in stations}
        missing_metadata_codes = sorted(missing - matched_codes)
        missing_sample_codes = sorted(
            code for code in matched_codes if elevations.get(code) is None
        )
        unavailable_count = len(missing_metadata_codes) + len(missing_sample_codes)
        logger.info(
            "Station elevations processed model=%s initialization=%s "
            "flushed=%s unavailable=%s elapsed_seconds=%.2f",
            model,
            model_run_timestamp,
            len(missing) - unavailable_count,
            unavailable_count,
            perf_counter() - started,
        )
        if missing_metadata_codes:
            logger.warning(
                "Station metadata unavailable model=%s initialization=%s station_codes=%s",
                model,
                model_run_timestamp,
                missing_metadata_codes,
            )
        if missing_sample_codes:
            logger.warning(
                "Model elevation samples unavailable model=%s initialization=%s station_codes=%s",
                model,
                model_run_timestamp,
                missing_sample_codes,
            )
