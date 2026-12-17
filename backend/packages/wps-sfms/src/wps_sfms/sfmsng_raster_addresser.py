"""
Raster key addresser for the WPS fire weather processing pipeline.

Uses a `sfms_ng/` S3 root prefix, completely separate from the legacy
`sfms/` storage used by RasterKeyAddresser.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime

from wps_shared.run_type import RunType
from wps_shared.sfms.cadence import DAILY_CADENCE, HOURLY_CADENCE, Cadence
from wps_shared.sfms.raster_addresser import (
    PRIMARY_FBP_PARAMETERS,
    BaseRasterAddresser,
    FBPParameter,
    FWIParameter,
    GDALPath,
    S3Key,
    SFMSInterpolatedWeatherParameter,
)
from wps_shared.utils.time import assert_all_utc

from wps_sfms.raster_inputs import (
    FoliarMoistureContentInputs,
    FWIInputs,
    IgnitionProbabilityInputs,
    PrimaryFireBehaviourInputs,
)

RUN_DATETIME_FILENAME_FORMAT = "%Y-%m-%dT%H-%M-%S.%fZ"
"""UTC format for run manifest file names: ISO 8601 with dashes for colons, and microseconds."""

# the S3 object name under static/ and static/archive/, so renaming it changes where the grass
# curing raster is read from and archived to
GRASS_CURING_RASTER_NAME = "percent_grass_curing"

FWI_WEATHER_INPUTS = (
    SFMSInterpolatedWeatherParameter.TEMP,
    SFMSInterpolatedWeatherParameter.RH,
    SFMSInterpolatedWeatherParameter.PRECIP,
    SFMSInterpolatedWeatherParameter.WIND_SPEED,
)
"""The same-day weather rasters an FWI index calculation reads."""


@dataclass(frozen=True)
class RasterKeyFormat:
    """How a cadence's raster keys are dated: the folder they go in and the stamp in the name."""

    folder: str
    stamp: str


RASTER_KEY_FORMATS: Mapping[Cadence, RasterKeyFormat] = {
    DAILY_CADENCE: RasterKeyFormat(folder="%Y/%m/%d", stamp="%Y%m%d"),
    HOURLY_CADENCE: RasterKeyFormat(folder="hourly/%Y/%m/%d/%H", stamp="%Y%m%d%H"),
}
"""Raster key dating per cadence, e.g. ``2024/04/15/ffmc_20240415.tif`` for daily and
``hourly/2024/04/15/20/ffmc_2024041520.tif`` for hourly."""

RASTER_DAY_FOLDERS: Mapping[Cadence, str] = {
    DAILY_CADENCE: "%Y/%m/%d",
    HOURLY_CADENCE: "hourly/%Y/%m/%d",
}
"""The folder every raster of a cadence on one UTC day is under."""


class SFMSNGRasterAddresser(BaseRasterAddresser):
    """
    Raster key addresser for the new SFMS processing pipeline.

    All dynamic raster outputs are stored under the `sfms_ng/` root prefix,
    keeping them fully separate from the legacy SFMS storage at `sfms/`.
    """

    def __init__(self):
        super().__init__()
        self.root = "sfms_ng"

    def get_raster_key(
        self, datetime_utc: datetime, run_type: RunType, name: str, cadence: Cadence
    ) -> S3Key:
        """S3 key for a run's ``name`` raster at ``datetime_utc``, dated by its cadence."""
        assert_all_utc(datetime_utc)
        key_format = RASTER_KEY_FORMATS[cadence]
        folder = datetime_utc.strftime(key_format.folder)
        stamp = datetime_utc.strftime(key_format.stamp)
        return S3Key(f"{self.root}/{run_type.value}/{folder}/{name}_{stamp}.tif")

    def get_raster_prefix(self, day: date, run_type: RunType, cadence: Cadence) -> str:
        """
        S3 prefix every raster of a run's ``cadence`` on a UTC ``day`` is under, e.g.
        ``sfms_ng/actual/hourly/2024/04/15/``, to list a day's rasters in one request.
        """
        return f"{self.root}/{run_type.value}/{day.strftime(RASTER_DAY_FOLDERS[cadence])}/"

    def get_weather_key(
        self,
        datetime_utc: datetime,
        weather_param: SFMSInterpolatedWeatherParameter,
        run_type: RunType,
        cadence: Cadence = DAILY_CADENCE,
    ) -> S3Key:
        """
        S3 key for an interpolated weather parameter raster.

        Daily: sfms_ng/{run_type}/YYYY/MM/DD/{param}_YYYYMMDD.tif
        Hourly: sfms_ng/{run_type}/hourly/YYYY/MM/DD/HH/{param}_YYYYMMDDHH.tif
        """
        return self.get_raster_key(datetime_utc, run_type, weather_param.value, cadence)

    def get_actual_weather_key(
        self, datetime_utc: datetime, weather_param: SFMSInterpolatedWeatherParameter
    ) -> S3Key:
        """Compatibility wrapper for actual weather raster keys."""
        return self.get_weather_key(datetime_utc, weather_param, RunType.ACTUAL)

    def get_forecast_weather_key(
        self, datetime_utc: datetime, weather_param: SFMSInterpolatedWeatherParameter
    ) -> S3Key:
        """Compatibility wrapper for forecast weather raster keys."""
        return self.get_weather_key(datetime_utc, weather_param, RunType.FORECAST)

    def get_index_key(
        self,
        datetime_utc: datetime,
        fwi_param: FWIParameter,
        run_type: RunType,
        cadence: Cadence = DAILY_CADENCE,
    ) -> S3Key:
        """
        S3 key for an FWI index raster output.

        Daily: sfms_ng/{run_type}/YYYY/MM/DD/{param}_YYYYMMDD.tif
        Hourly: sfms_ng/{run_type}/hourly/YYYY/MM/DD/HH/{param}_YYYYMMDDHH.tif
        """
        return self.get_raster_key(datetime_utc, run_type, fwi_param.value, cadence)

    def get_danger_rating_key(self, datetime_utc: datetime, run_type: RunType) -> S3Key:
        """S3 key for a station interpolated danger rating raster."""
        return self.get_raster_key(datetime_utc, run_type, "danger_rating", DAILY_CADENCE)

    def get_actual_index_key(self, datetime_utc: datetime, fwi_param: FWIParameter) -> S3Key:
        """Compatibility wrapper for actual FWI index raster keys."""
        return self.get_index_key(datetime_utc, fwi_param, RunType.ACTUAL)

    def get_forecast_index_key(self, datetime_utc: datetime, fwi_param: FWIParameter) -> S3Key:
        """Compatibility wrapper for forecast FWI index raster keys."""
        return self.get_index_key(datetime_utc, fwi_param, RunType.FORECAST)

    def get_fbp_key(
        self, datetime_utc: datetime, fbp_param: FBPParameter, run_type: RunType
    ) -> S3Key:
        """S3 key for a calculated FBP parameter raster."""
        return self.get_raster_key(datetime_utc, run_type, fbp_param.value, DAILY_CADENCE)

    def get_static_key(self, filename: str) -> S3Key:
        """S3 key for a static raster under the sfms_ng static prefix."""
        return S3Key(f"{self.root}/static/{filename}")

    def get_elevation_key(self) -> S3Key:
        """S3 key for the BC elevation raster used in shared FMC/FBP calculations."""
        return self.get_static_key("bc_elevation.tif")

    def get_latitude_key(self) -> S3Key:
        """S3 key for the latitude raster used in shared FMC/FBP calculations."""
        return self.get_static_key("latitude.tif")

    def get_longitude_key(self) -> S3Key:
        """S3 key for the longitude raster used in shared FMC/FBP calculations."""
        return self.get_static_key("longitude.tif")

    def get_slope_key(self) -> S3Key:
        """S3 key for the BC slope raster used in primary FBP calculations."""
        return self.get_static_key("bc_slope.tif")

    def get_aspect_key(self) -> S3Key:
        """S3 key for the BC aspect raster used in primary FBP calculations."""
        return self.get_static_key("bc_aspect.tif")

    def get_grass_curing_key(self) -> S3Key:
        """S3 key for the current percent grass curing raster used in primary FBP calculations."""
        return self.get_static_key(f"{GRASS_CURING_RASTER_NAME}.tif")

    def get_grass_curing_archive_key(self, content_hash: str) -> S3Key:
        """S3 key for an archived copy of the grass curing raster, addressed by its SHA-256 hash."""
        return self.get_static_key(f"archive/{GRASS_CURING_RASTER_NAME}/{content_hash}.tif")

    def get_julian_key(self, name: str) -> S3Key:
        """S3 key for the current Julian date raster ``name``, e.g. ``green_up_on``."""
        return self.get_static_key(f"julian/{name}.tif")

    def get_julian_archive_key(self, name: str, content_hash: str) -> S3Key:
        """S3 key for an archived copy of a Julian date raster, addressed by its SHA-256 hash."""
        return self.get_static_key(f"julian/archive/{name}/{content_hash}.tif")

    def get_temporal_fuel_key(self, target_date: date, version: int) -> S3Key:
        """
        S3 key for a versioned temporal fuel raster for one calendar date.

        Format: sfms_ng/fuel/temporal/YYYY/MM/DD/{version}/fuelYYYY_MM_DD_{version}.tif
        """
        date_str = target_date.strftime("%Y_%m_%d")
        return S3Key(
            f"{self.root}/fuel/temporal/{target_date.year:04d}/{target_date.month:02d}/"
            f"{target_date.day:02d}/{version}/fuel{date_str}_{version}.tif"
        )

    def get_national_fuel_codes_key(self) -> S3Key:
        """S3 key for the JSON national fuel lookup that describes every temporal fuel raster."""
        return S3Key(f"{self.root}/fuel/temporal/fuel_codes_lookup.json")

    def get_fmc_key(self, target_date: date) -> S3Key:
        """S3 key for the shared Foliar Moisture Content raster for one calendar date."""
        date_str = target_date.strftime("%Y%m%d")
        return S3Key(
            f"{self.root}/static/fmc/{target_date.year:04d}/{target_date.month:02d}/"
            f"{target_date.day:02d}/fmc_{date_str}.tif"
        )

    def get_run_manifest_prefix(
        self, run_type: RunType, for_date: date, cadence: Cadence = DAILY_CADENCE
    ) -> S3Key:
        """
        prefix for manifests of one target date, run type and cadence.

        Each cadence's manifests are kept in their own folder, so the daily run's lookups only
        see daily manifests: hourly manifests are under ``runs/{run_type}/hourly/``.
        """
        cadence_folder = "" if cadence == DAILY_CADENCE else f"{cadence.name}/"
        return S3Key(
            f"{self.root}/runs/{run_type.value}/{cadence_folder}{for_date.year:04d}/"
            f"{for_date.month:02d}/{for_date.day:02d}/target-{for_date.isoformat()}_run-"
        )

    def get_run_manifest_key(
        self,
        run_type: RunType,
        for_date: date,
        run_datetime: datetime,
        cadence: Cadence = DAILY_CADENCE,
    ) -> S3Key:
        """
        S3 key for one SFMS run's input/output manifest.

        Format: sfms_ng/runs/{run_type}/YYYY/MM/DD/target-{for_date}_run-{run_datetime}.json,
        where YYYY/MM/DD is the target date, mirroring the rasters' layout, and the run datetime is
        UTC. Hourly runs' manifests are under sfms_ng/runs/{run_type}/hourly/. Every run of a
        target date lands in its folder under its own run datetime, so re-runs never overwrite a
        manifest, and the fixed-width names sort chronologically.
        """
        assert_all_utc(run_datetime)
        run_datetime_str = run_datetime.strftime(RUN_DATETIME_FILENAME_FORMAT)
        prefix = self.get_run_manifest_prefix(run_type, for_date, cadence)
        return S3Key(f"{prefix}{run_datetime_str}.json")

    def get_fmc_inputs(
        self,
        target_dates: Iterable[date],
        fuel_key: GDALPath,
    ) -> FoliarMoistureContentInputs:
        """Build the static dependencies and output keys for daily FMC calculations."""
        return FoliarMoistureContentInputs(
            fuel_key=fuel_key,
            elevation_key=self.gdal_path(self.get_elevation_key()),
            latitude_key=self.gdal_path(self.get_latitude_key()),
            longitude_key=self.gdal_path(self.get_longitude_key()),
            output_keys={
                target_date: self.get_fmc_key(target_date) for target_date in target_dates
            },
        )

    def get_primary_fire_behaviour_inputs(
        self,
        datetime_to_process: datetime,
        run_type: RunType,
        *,
        fuel_key: GDALPath,
        percent_conifer_key: GDALPath,
        grass_curing_key: GDALPath,
        ffmc_key: GDALPath,
        bui_key: GDALPath,
        wind_speed_key: GDALPath,
        wind_direction_key: GDALPath,
        fmc_key: GDALPath,
        slope_key: GDALPath,
        aspect_key: GDALPath,
    ) -> PrimaryFireBehaviourInputs:
        """Build the raster dependencies for the same-day primary FBP calculation."""
        assert_all_utc(datetime_to_process)
        return PrimaryFireBehaviourInputs(
            fuel_key=fuel_key,
            ffmc_key=ffmc_key,
            bui_key=bui_key,
            wind_speed_key=wind_speed_key,
            wind_direction_key=wind_direction_key,
            slope_key=slope_key,
            aspect_key=aspect_key,
            percent_conifer_key=percent_conifer_key,
            grass_curing_key=grass_curing_key,
            fmc_key=fmc_key,
            output_keys={
                parameter: self.get_fbp_key(datetime_to_process, parameter, run_type)
                for parameter in PRIMARY_FBP_PARAMETERS
            },
            run_type=run_type,
        )

    def get_ignition_probability_inputs(
        self,
        datetime_to_process: datetime,
        run_type: RunType,
        *,
        fuel_key: GDALPath,
        index_keys: Mapping[FWIParameter, S3Key],
    ) -> IgnitionProbabilityInputs:
        """Build the raster dependencies for the same-day ignition probability calculation.

        :param index_keys: The run's FWI index rasters, of which the equations read every index
            but FWI
        """
        assert_all_utc(datetime_to_process)
        return IgnitionProbabilityInputs(
            fuel_key=fuel_key,
            ffmc_key=self.gdal_path(index_keys[FWIParameter.FFMC]),
            dmc_key=self.gdal_path(index_keys[FWIParameter.DMC]),
            dc_key=self.gdal_path(index_keys[FWIParameter.DC]),
            isi_key=self.gdal_path(index_keys[FWIParameter.ISI]),
            bui_key=self.gdal_path(index_keys[FWIParameter.BUI]),
            output_key=self.get_fbp_key(
                datetime_to_process, FBPParameter.IGNITION_PROBABILITY, run_type
            ),
            run_type=run_type,
        )

    def get_fwi_inputs(
        self,
        datetime_to_process: datetime,
        fwi_param: FWIParameter,
        run_type: RunType,
        weather_keys: Mapping[SFMSInterpolatedWeatherParameter, S3Key],
        index_keys: Mapping[FWIParameter, S3Key],
        cadence: Cadence = DAILY_CADENCE,
    ) -> FWIInputs:
        """Build FWIInputs for one index calculation from the rasters it reads.

        :param datetime_to_process: UTC datetime being processed
        :param fwi_param: Which FWI parameter to calculate
        :param run_type: Run type for the output key
        :param weather_keys: The run's same-day weather rasters
        :param index_keys: The index rasters the calculation reads
        :param cadence: Cadence of the output raster
        :return: FWIInputs ready for FWIProcessor
        """
        assert_all_utc(datetime_to_process)
        return FWIInputs(
            weather_keys={
                param: self.gdal_path(weather_keys[param]) for param in FWI_WEATHER_INPUTS
            },
            index_keys={param: self.gdal_path(key) for param, key in index_keys.items()},
            output_key=self.get_index_key(datetime_to_process, fwi_param, run_type, cadence),
            run_type=run_type,
        )
