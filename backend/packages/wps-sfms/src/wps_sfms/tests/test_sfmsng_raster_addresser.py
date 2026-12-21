from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

import pytest
from wps_shared.run_type import RunType
from wps_shared.sfms.cadence import DAILY_CADENCE, HOURLY_CADENCE
from wps_shared.sfms.raster_addresser import (
    FBPParameter,
    FWIParameter,
    SFMSInterpolatedWeatherParameter,
)

from wps_sfms.sfmsng_raster_addresser import SFMSNGRasterAddresser

# 2024-04-15 20:00 UTC
TEST_DATETIME = datetime(2024, 4, 15, 20, 0, 0, tzinfo=timezone.utc)
NON_UTC = datetime(2024, 4, 15, 13, 0, 0, tzinfo=ZoneInfo("America/Vancouver"))


@pytest.fixture
def addresser():
    return SFMSNGRasterAddresser()


class TestTemporalFuelKeys:
    @pytest.mark.parametrize(
        "run_type,expected_key",
        [
            (RunType.ACTUAL, "sfms_ng/actual/2024/04/15/danger_rating_20240415.tif"),
            (RunType.FORECAST, "sfms_ng/forecast/2024/04/15/danger_rating_20240415.tif"),
        ],
    )
    def test_danger_rating_key(self, addresser, run_type, expected_key):
        assert addresser.get_danger_rating_key(TEST_DATETIME, run_type) == expected_key

    def test_julian_keys_use_julian_static_prefix(self, addresser: SFMSNGRasterAddresser):
        assert addresser.get_julian_key("green_up_on") == "sfms_ng/static/julian/green_up_on.tif"

    def test_julian_archive_key_is_addressed_by_hash(self, addresser: SFMSNGRasterAddresser):
        assert (
            addresser.get_julian_archive_key("green_up_on", "abc123")
            == "sfms_ng/static/julian/archive/green_up_on/abc123.tif"
        )

    def test_grass_curing_archive_key_is_addressed_by_hash(self, addresser: SFMSNGRasterAddresser):
        assert (
            addresser.get_grass_curing_archive_key("abc123")
            == "sfms_ng/static/archive/percent_grass_curing/abc123.tif"
        )

    def test_temporal_fuel_keys_are_dated_and_versioned(self, addresser: SFMSNGRasterAddresser):
        assert addresser.get_temporal_fuel_key(date(2026, 6, 1), 2) == (
            "sfms_ng/fuel/temporal/2026/06/01/2/fuel2026_06_01_2.tif"
        )
        assert addresser.get_national_fuel_codes_key() == (
            "sfms_ng/fuel/temporal/fuel_codes_lookup.json"
        )


class TestStaticKeys:
    def test_get_fmc_key_uses_shared_static_date_path(self, addresser: SFMSNGRasterAddresser):
        assert addresser.get_fmc_key(date(2024, 4, 15)) == (
            "sfms_ng/static/fmc/2024/04/15/fmc_20240415.tif"
        )

    @pytest.mark.parametrize(
        "method_name,expected_key",
        [
            ("get_slope_key", "sfms_ng/static/bc_slope.tif"),
            ("get_aspect_key", "sfms_ng/static/bc_aspect.tif"),
            ("get_latitude_key", "sfms_ng/static/latitude.tif"),
            ("get_longitude_key", "sfms_ng/static/longitude.tif"),
            ("get_elevation_key", "sfms_ng/static/bc_elevation.tif"),
            ("get_grass_curing_key", "sfms_ng/static/percent_grass_curing.tif"),
        ],
    )
    def test_static_lookup_helpers(
        self, addresser: SFMSNGRasterAddresser, method_name: str, expected_key: str
    ):
        assert getattr(addresser, method_name)() == expected_key


class TestRunManifestKeys:
    def test_manifest_key_uses_the_target_date_folder(self, addresser: SFMSNGRasterAddresser):
        assert (
            addresser.get_run_manifest_key(
                RunType.ACTUAL,
                date(2026, 10, 13),
                datetime(2026, 10, 13, 20, 45, 0, tzinfo=timezone.utc),
            )
            == "sfms_ng/runs/actual/2026/10/13/target-2026-10-13_run-2026-10-13T20-45-00.000000Z.json"
        )

    def test_forecast_manifest_key_uses_the_forecast_date_folder(
        self, addresser: SFMSNGRasterAddresser
    ):
        # forecast runs process dates after the run datetime; the folder is the forecast date
        assert (
            addresser.get_run_manifest_key(
                RunType.FORECAST,
                date(2026, 10, 14),
                datetime(2026, 10, 13, 20, 45, 0, tzinfo=timezone.utc),
            )
            == "sfms_ng/runs/forecast/2026/10/14/target-2026-10-14_run-2026-10-13T20-45-00.000000Z.json"
        )

    def test_manifest_key_zero_pads_the_run_datetime_parts(self, addresser: SFMSNGRasterAddresser):
        assert (
            addresser.get_run_manifest_key(
                RunType.ACTUAL, date(2026, 1, 2), datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
            )
            == "sfms_ng/runs/actual/2026/01/02/target-2026-01-02_run-2026-01-02T03-04-05.000000Z.json"
        )

    def test_manifest_key_preserves_run_datetime_microseconds(
        self, addresser: SFMSNGRasterAddresser
    ):
        assert (
            addresser.get_run_manifest_key(
                RunType.ACTUAL,
                date(2026, 1, 2),
                datetime(2026, 1, 2, 3, 4, 5, 123456, tzinfo=timezone.utc),
            )
            == "sfms_ng/runs/actual/2026/01/02/target-2026-01-02_run-2026-01-02T03-04-05.123456Z.json"
        )

    def test_non_utc_raises(self, addresser: SFMSNGRasterAddresser):
        for_date = date(2026, 10, 13)
        with pytest.raises(AssertionError, match="is not in UTC"):
            addresser.get_run_manifest_key(RunType.ACTUAL, for_date, NON_UTC)


class TestGetActualWeatherKey:
    @pytest.mark.parametrize(
        "weather_param,expected_key",
        [
            (
                SFMSInterpolatedWeatherParameter.TEMP,
                "sfms_ng/actual/2024/04/15/temperature_20240415.tif",
            ),
            (
                SFMSInterpolatedWeatherParameter.RH,
                "sfms_ng/actual/2024/04/15/relative_humidity_20240415.tif",
            ),
            (
                SFMSInterpolatedWeatherParameter.WIND_SPEED,
                "sfms_ng/actual/2024/04/15/wind_speed_20240415.tif",
            ),
            (
                SFMSInterpolatedWeatherParameter.WIND_DIRECTION,
                "sfms_ng/actual/2024/04/15/wind_direction_20240415.tif",
            ),
            (
                SFMSInterpolatedWeatherParameter.PRECIP,
                "sfms_ng/actual/2024/04/15/precipitation_20240415.tif",
            ),
        ],
    )
    def test_weather_params(
        self,
        addresser: SFMSNGRasterAddresser,
        weather_param: SFMSInterpolatedWeatherParameter,
        expected_key,
    ):
        assert addresser.get_actual_weather_key(TEST_DATETIME, weather_param) == expected_key

    def test_zero_pads_month_and_day(self, addresser: SFMSNGRasterAddresser):
        dt = datetime(2024, 3, 5, 20, 0, 0, tzinfo=timezone.utc)
        result = addresser.get_actual_weather_key(dt, SFMSInterpolatedWeatherParameter.TEMP)
        assert result == "sfms_ng/actual/2024/03/05/temperature_20240305.tif"

    def test_non_utc_raises(self, addresser: SFMSNGRasterAddresser):
        with pytest.raises(AssertionError, match="is not in UTC"):
            addresser.get_actual_weather_key(NON_UTC, SFMSInterpolatedWeatherParameter.TEMP)


class TestGetActualIndexKey:
    @pytest.mark.parametrize(
        "fwi_param,expected_key",
        [
            (FWIParameter.FFMC, "sfms_ng/actual/2024/04/15/ffmc_20240415.tif"),
            (FWIParameter.DMC, "sfms_ng/actual/2024/04/15/dmc_20240415.tif"),
            (FWIParameter.DC, "sfms_ng/actual/2024/04/15/dc_20240415.tif"),
        ],
    )
    def test_fwi_params(self, addresser: SFMSNGRasterAddresser, fwi_param, expected_key):
        assert addresser.get_actual_index_key(TEST_DATETIME, fwi_param) == expected_key

    def test_non_utc_raises(self, addresser: SFMSNGRasterAddresser):
        with pytest.raises(AssertionError, match="is not in UTC"):
            addresser.get_actual_index_key(NON_UTC, FWIParameter.FFMC)


class TestHourlyKeys:
    def test_weather_key_is_in_its_hours_folder(self, addresser: SFMSNGRasterAddresser):
        key = addresser.get_weather_key(
            TEST_DATETIME, SFMSInterpolatedWeatherParameter.TEMP, RunType.ACTUAL, HOURLY_CADENCE
        )

        assert key == "sfms_ng/actual/hourly/2024/04/15/20/temperature_2024041520.tif"

    def test_index_key_is_in_its_hours_folder(self, addresser: SFMSNGRasterAddresser):
        key = addresser.get_index_key(
            TEST_DATETIME, FWIParameter.FFMC, RunType.ACTUAL, HOURLY_CADENCE
        )

        assert key == "sfms_ng/actual/hourly/2024/04/15/20/ffmc_2024041520.tif"

    def test_zero_pads_the_hour(self, addresser: SFMSNGRasterAddresser):
        dt = datetime(2024, 3, 5, 7, 40, tzinfo=timezone.utc)

        key = addresser.get_index_key(dt, FWIParameter.ISI, RunType.FORECAST, HOURLY_CADENCE)

        assert key == "sfms_ng/forecast/hourly/2024/03/05/07/isi_2024030507.tif"

    def test_non_utc_raises(self, addresser: SFMSNGRasterAddresser):
        with pytest.raises(AssertionError, match="is not in UTC"):
            addresser.get_index_key(NON_UTC, FWIParameter.FFMC, RunType.ACTUAL, HOURLY_CADENCE)


class TestHourlyRunManifestKey:
    def test_hourly_manifests_are_kept_apart_from_daily_ones(
        self, addresser: SFMSNGRasterAddresser
    ):
        run_datetime = datetime(2024, 4, 15, 20, 40, 1, 123456, tzinfo=timezone.utc)

        key = addresser.get_run_manifest_key(
            RunType.ACTUAL, date(2024, 4, 15), run_datetime, HOURLY_CADENCE
        )

        assert key == (
            "sfms_ng/runs/actual/hourly/2024/04/15/"
            "target-2024-04-15_run-2024-04-15T20-40-01.123456Z.json"
        )
        assert not key.startswith(
            addresser.get_run_manifest_prefix(RunType.ACTUAL, date(2024, 4, 15))
        )


class TestRasterPrefix:
    @pytest.mark.parametrize(
        "cadence,prefix",
        [
            (DAILY_CADENCE, "sfms_ng/actual/2024/04/15/"),
            (HOURLY_CADENCE, "sfms_ng/actual/hourly/2024/04/15/"),
        ],
        ids=["daily", "hourly"],
    )
    def test_raster_prefix_holds_every_raster_of_the_day(
        self, addresser: SFMSNGRasterAddresser, cadence, prefix
    ):
        late_in_the_day = TEST_DATETIME.replace(hour=23)

        assert addresser.get_raster_prefix(TEST_DATETIME.date(), RunType.ACTUAL, cadence) == prefix
        key = addresser.get_index_key(late_in_the_day, FWIParameter.FFMC, RunType.ACTUAL, cadence)
        assert key.startswith(prefix)


class TestFBPKeys:
    def test_fbp_key_uses_sfc_parameter(self, addresser: SFMSNGRasterAddresser):
        assert addresser.get_fbp_key(TEST_DATETIME, FBPParameter.SFC, RunType.ACTUAL) == (
            "sfms_ng/actual/2024/04/15/sfc_20240415.tif"
        )

    def test_percent_conifer_key_uses_year(self, addresser: SFMSNGRasterAddresser):
        assert addresser.get_percent_conifer_key(2024) == "sfms/static/m12_2024.tif"

    def test_percent_dead_conifer_key_uses_year(self, addresser: SFMSNGRasterAddresser):
        assert addresser.get_percent_dead_conifer_key(2024) == "sfms/static/m34_2024.tif"


class TestGetForecastKeys:
    @pytest.mark.parametrize(
        "weather_param,expected_key",
        [
            (
                SFMSInterpolatedWeatherParameter.TEMP,
                "sfms_ng/forecast/2024/04/15/temperature_20240415.tif",
            ),
            (
                SFMSInterpolatedWeatherParameter.RH,
                "sfms_ng/forecast/2024/04/15/relative_humidity_20240415.tif",
            ),
            (
                SFMSInterpolatedWeatherParameter.WIND_SPEED,
                "sfms_ng/forecast/2024/04/15/wind_speed_20240415.tif",
            ),
            (
                SFMSInterpolatedWeatherParameter.WIND_DIRECTION,
                "sfms_ng/forecast/2024/04/15/wind_direction_20240415.tif",
            ),
            (
                SFMSInterpolatedWeatherParameter.PRECIP,
                "sfms_ng/forecast/2024/04/15/precipitation_20240415.tif",
            ),
        ],
    )
    def test_forecast_weather_params(
        self,
        addresser: SFMSNGRasterAddresser,
        weather_param: SFMSInterpolatedWeatherParameter,
        expected_key,
    ):
        assert addresser.get_forecast_weather_key(TEST_DATETIME, weather_param) == expected_key

    @pytest.mark.parametrize(
        "fwi_param,expected_key",
        [
            (FWIParameter.FFMC, "sfms_ng/forecast/2024/04/15/ffmc_20240415.tif"),
            (FWIParameter.DMC, "sfms_ng/forecast/2024/04/15/dmc_20240415.tif"),
            (FWIParameter.DC, "sfms_ng/forecast/2024/04/15/dc_20240415.tif"),
            (FWIParameter.ISI, "sfms_ng/forecast/2024/04/15/isi_20240415.tif"),
            (FWIParameter.BUI, "sfms_ng/forecast/2024/04/15/bui_20240415.tif"),
            (FWIParameter.FWI, "sfms_ng/forecast/2024/04/15/fwi_20240415.tif"),
        ],
    )
    def test_forecast_index_params(self, addresser: SFMSNGRasterAddresser, fwi_param, expected_key):
        assert addresser.get_forecast_index_key(TEST_DATETIME, fwi_param) == expected_key
