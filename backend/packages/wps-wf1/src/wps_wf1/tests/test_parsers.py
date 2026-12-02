import math
from datetime import datetime, timedelta, timezone

import pytest
from pytest import approx
from wps_shared.db.models.auto_spatial_advisory import RunTypeEnum
from wps_shared.db.models.observations import HourlyActual
from wps_shared.schemas.sfms import SFMSDaily, SFMSHourly
from wps_wf1.parsers import (
    parse_hourly_actual,
    sfms_daily_mapper,
    sfms_hourly_mapper,
)

TEST_FOR_DATETIME = datetime(2025, 7, 15, 20, tzinfo=timezone.utc)


def _make_raw_daily(
    station_code,
    record_type="ACTUAL",
    status="ACTIVE",
    lat=49.0,
    lon=-123.0,
    elevation=100,
    site_type="WXSTN_TEL",
    **weather_fields,
):
    defaults = {
        "weatherTimestamp": int(TEST_FOR_DATETIME.timestamp() * 1000),
        "temperature": None,
        "relativeHumidity": None,
        "precipitation": None,
        "windSpeed": None,
        "windDirection": None,
    }
    defaults.update(weather_fields)
    return {
        "stationData": {
            "stationCode": station_code,
            "stationStatus": {"id": status},
            "siteType": {"id": site_type},
            "latitude": lat,
            "longitude": lon,
            "elevation": elevation,
        },
        "recordType": {"id": record_type},
        **defaults,
    }


def _make_raw_hourly(
    station_code,
    hour_of_interest: datetime = TEST_FOR_DATETIME,
    status="ACTIVE",
    lat=49.0,
    lon=-123.0,
    elevation=100,
    site_type="WXSTN_TEL",
    **fields,
):
    """A raw WF1 hourly; ``fields`` set or override any of its top-level fields, by WF1 name."""
    return {
        "stationData": {
            "stationCode": station_code,
            "stationStatus": {"id": status},
            "siteType": {"id": site_type},
            "latitude": lat,
            "longitude": lon,
            "elevation": elevation,
        },
        "hourlyMeasurementTypeCode": {"id": "ACTUAL"},
        "weatherTimestamp": int(hour_of_interest.timestamp() * 1000),
        "temperature": None,
        "relativeHumidity": None,
        "precipitation": None,
        "windSpeed": None,
        "windDirection": None,
        **fields,
    }


class TestParseHourlyActual:
    def test_parse_hourly_actual(self):
        """Valid fields are set when values exist"""
        raw_actual = {
            "weatherTimestamp": datetime.now(tz=timezone.utc).timestamp(),
            "temperature": 0.0,
            "relativeHumidity": 0.0,
            "windSpeed": 0.0,
            "windDirection": 0.0,
            "precipitation": 0.0,
            "fineFuelMoistureCode": 0.0,
            "initialSpreadIndex": 0.0,
            "fireWeatherIndex": 0.0,
        }

        hourly_actual = parse_hourly_actual(1, raw_actual)
        assert isinstance(hourly_actual, HourlyActual)
        assert hourly_actual.rh_valid is True
        assert hourly_actual.temp_valid is True
        assert hourly_actual.wdir_valid is True
        assert hourly_actual.precip_valid is True
        assert hourly_actual.wspeed_valid is True

    def test_invalid_metrics(self):
        """Metric valid flags should be false"""

        raw_actual = {
            "weatherTimestamp": datetime.now(tz=timezone.utc).timestamp(),
            "temperature": 0.0,
            "relativeHumidity": 101,
            "windSpeed": -1,
            "windDirection": 361,
            "precipitation": -1,
            "fineFuelMoistureCode": 0.0,
            "initialSpreadIndex": 0.0,
            "fireWeatherIndex": 0.0,
        }

        hourly_actual = parse_hourly_actual(1, raw_actual)
        assert isinstance(hourly_actual, HourlyActual)
        assert hourly_actual.temp_valid is True
        assert hourly_actual.rh_valid is False
        assert hourly_actual.precip_valid is False
        assert hourly_actual.wspeed_valid is False
        assert hourly_actual.wdir_valid is False

    def test_invalid_metrics_from_wfwx(self):
        """Metric valid flags should be false"""

        raw_actual = {
            "weatherTimestamp": datetime.now(tz=timezone.utc).timestamp(),
            "temperature": 0.0,
            "relativeHumidity": 101,
            "windSpeed": -1,
            "windDirection": 361,
            "fineFuelMoistureCode": 0.0,
            "initialSpreadIndex": 0.0,
            "fireWeatherIndex": 0.0,
            "observationValid": False,
            "observationValidComment": "Precipitation can not be null.",
        }

        hourly_actual = parse_hourly_actual(1, raw_actual)
        assert isinstance(hourly_actual, HourlyActual)
        assert hourly_actual.temp_valid is True
        assert hourly_actual.rh_valid is False
        assert hourly_actual.precip_valid is False
        assert hourly_actual.wspeed_valid is False
        assert hourly_actual.wdir_valid is False
        assert hourly_actual.precipitation is math.nan


class TestSfmsDailyMapper:
    def test_maps_actual_with_all_weather_fields(self):
        raw = _make_raw_daily(
            100,
            elevation=150,
            temperature=15.0,
            dewPoint=5.0,
            relativeHumidity=50.0,
            precipitation=2.5,
            windSpeed=10.0,
            windDirection=180.0,
            fineFuelMoistureCode=85.0,
            duffMoistureCode=30.0,
            droughtCode=200.0,
            dangerForest=3,
        )

        result = sfms_daily_mapper([raw])

        assert len(result) == 1
        assert result[0] == SFMSDaily(
            code=100,
            for_datetime=TEST_FOR_DATETIME,
            run_type=RunTypeEnum.actual,
            lat=49.0,
            lon=-123.0,
            elevation=150,
            temperature=15.0,
            dewpoint=5.0,
            relative_humidity=50.0,
            precipitation=2.5,
            wind_speed=10.0,
            wind_direction=180.0,
            ffmc=85.0,
            dmc=30.0,
            dc=200.0,
            danger_rating=3,
        )

    @pytest.mark.parametrize("danger_fields", [{}, {"dangerForest": None}])
    def test_maps_missing_or_null_danger_rating(self, danger_fields):
        raw = _make_raw_daily(100, **danger_fields)

        result = sfms_daily_mapper([raw])

        assert result[0].danger_rating is None

    def test_maps_none_weather_fields(self):
        raw = _make_raw_daily(100)

        result = sfms_daily_mapper([raw])

        assert len(result) == 1
        actual = result[0]
        assert actual.temperature is None
        assert actual.relative_humidity is None
        assert actual.precipitation is None
        assert actual.wind_speed is None
        assert actual.wind_direction is None
        assert actual.ffmc is None
        assert actual.dmc is None
        assert actual.dc is None

    def test_maps_manual_record_type_as_actual(self):
        raw = _make_raw_daily(100, record_type="MANUAL", temperature=15.0)

        result = sfms_daily_mapper([raw])

        assert len(result) == 1
        assert result[0].code == 100
        assert result[0].for_datetime == TEST_FOR_DATETIME
        assert result[0].run_type == RunTypeEnum.actual
        assert result[0].temperature == approx(15.0)

    def test_maps_forecast_record_type(self):
        raw = _make_raw_daily(100, record_type="FORECAST", temperature=20.0)

        result = sfms_daily_mapper([raw])

        assert len(result) == 1
        assert result[0].run_type == RunTypeEnum.forecast

    def test_filters_inactive_station(self):
        raw = _make_raw_daily(100, status="INACTIVE", temperature=20.0)

        assert sfms_daily_mapper([raw]) == []

    @pytest.mark.parametrize("status", ["TEST", "PROJECT"])
    def test_filters_non_active_station(self, status):
        raw = _make_raw_daily(100, status=status, temperature=20.0)

        assert sfms_daily_mapper([raw]) == []

    def test_maps_unknown_site_type(self):
        raw = _make_raw_daily(100, site_type="UNKNOWN_TYPE", temperature=20.0)

        result = sfms_daily_mapper([raw])

        assert len(result) == 1
        assert result[0].code == 100

    def test_filters_unknown_record_type(self):
        raw = _make_raw_daily(100, record_type="UNKNOWN", temperature=20.0)

        assert sfms_daily_mapper([raw]) == []

    def test_maps_missing_site_type(self):
        raw = _make_raw_daily(100, temperature=20.0)
        del raw["stationData"]["siteType"]

        result = sfms_daily_mapper([raw])

        assert len(result) == 1
        assert result[0].code == 100

    def test_maps_null_site_type(self):
        raw = _make_raw_daily(100, temperature=20.0)
        raw["stationData"]["siteType"] = None

        result = sfms_daily_mapper([raw])

        assert len(result) == 1
        assert result[0].code == 100

    def test_filters_station_with_null_coordinates(self):
        raw = _make_raw_daily(100, lat=None, lon=None, temperature=20.0)

        assert sfms_daily_mapper([raw]) == []

    def test_maps_forecast_and_computes_dewpoint(self):
        raw = _make_raw_daily(
            100,
            record_type="FORECAST",
            elevation=150,
            temperature=20.0,
            relativeHumidity=50.0,
            precipitation=2.5,
            windSpeed=10.0,
            windDirection=180.0,
            fineFuelMoistureCode=85.0,
            duffMoistureCode=30.0,
            droughtCode=200.0,
            dangerForest=4,
        )

        result = sfms_daily_mapper([raw])

        assert len(result) == 1
        forecast = result[0]
        assert forecast.code == 100
        assert forecast.for_datetime == TEST_FOR_DATETIME
        assert forecast.run_type == RunTypeEnum.forecast
        assert forecast.lat == approx(49.0, abs=0)
        assert forecast.lon == approx(-123.0, abs=0)
        assert forecast.elevation == 150
        assert forecast.temperature == approx(20.0)
        assert forecast.relative_humidity == approx(50.0)
        assert forecast.dewpoint == approx(9.28, abs=0.01)
        assert forecast.precipitation == approx(2.5)
        assert forecast.wind_speed == approx(10.0)
        assert forecast.wind_direction == approx(180.0)
        assert forecast.ffmc == approx(85.0)
        assert forecast.dmc == approx(30.0)
        assert forecast.dc == approx(200.0)
        assert forecast.danger_rating == 4

    @pytest.mark.parametrize("record_type", ["ACTUAL", "MANUAL", "FORECAST"])
    def test_computes_missing_dewpoint_for_every_record_type(self, record_type):
        raw = _make_raw_daily(
            100,
            record_type=record_type,
            temperature=20.0,
            relativeHumidity=50.0,
        )

        result = sfms_daily_mapper([raw])

        assert result[0].dewpoint == approx(9.28, abs=0.01)

    def test_uses_supplied_forecast_dewpoint(self):
        raw = _make_raw_daily(
            100,
            record_type="FORECAST",
            temperature=20.0,
            dewPoint=4.0,
            relativeHumidity=50.0,
        )

        result = sfms_daily_mapper([raw])

        assert result[0].dewpoint == approx(4.0)

    def test_maps_actual_record_type(self):
        raw = _make_raw_daily(100, record_type="ACTUAL", temperature=20.0)

        result = sfms_daily_mapper([raw])

        assert len(result) == 1
        assert result[0].run_type == RunTypeEnum.actual

    def test_maps_manual_record_type(self):
        raw = _make_raw_daily(100, record_type="MANUAL", temperature=20.0)

        result = sfms_daily_mapper([raw])

        assert len(result) == 1
        assert result[0].run_type == RunTypeEnum.actual

    def test_forecast_uses_daily_station_metadata(self):
        raw = _make_raw_daily(
            100,
            record_type="FORECAST",
            lat=51.0,
            lon=-121.0,
            elevation=250,
            temperature=20.0,
            relativeHumidity=50.0,
        )

        result = sfms_daily_mapper([raw])

        assert result[0].lat == pytest.approx(51.0)
        assert result[0].lon == pytest.approx(-121.0)
        assert result[0].elevation == 250

    def test_empty_raw_dailies(self):
        assert sfms_daily_mapper([]) == []

    def test_multiple_stations_mixed_records(self):
        raw_dailies = [
            _make_raw_daily(100, temperature=10.0),
            _make_raw_daily(200, record_type="FORECAST", temperature=20.0),
            _make_raw_daily(
                200,
                record_type="MANUAL",
                lat=50.0,
                lon=-124.0,
                elevation=300,
                temperature=25.0,
            ),
            _make_raw_daily(100, status="INACTIVE", temperature=30.0),
        ]

        result = sfms_daily_mapper(raw_dailies)

        assert len(result) == 3
        assert result[0].code == 100
        assert result[0].temperature == pytest.approx(10.0)
        assert result[1].code == 200
        assert result[1].run_type == RunTypeEnum.forecast
        assert result[1].temperature == pytest.approx(20.0)
        assert result[2].code == 200
        assert result[2].run_type == RunTypeEnum.actual
        assert result[2].temperature == pytest.approx(25.0)

    def test_actuals_uses_daily_station_metadata(self):
        raw = _make_raw_daily(100, lat=49.0, lon=-123.0, elevation=150, temperature=5.0)

        result = sfms_daily_mapper([raw])

        assert result[0].lat == pytest.approx(49.0)
        assert result[0].lon == pytest.approx(-123.0)
        assert result[0].elevation == 150


class TestSfmsHourlyMapper:
    @pytest.mark.parametrize(
        "observation_valid, expected_codes",
        [(True, [100, 200]), (None, [100, 200]), (False, [200])],
    )
    def test_skips_hourlies_wf1_marks_invalid(self, observation_valid, expected_codes):
        flagged = {**_make_raw_hourly(100), "observationValidInd": observation_valid}
        if observation_valid is None:
            del flagged["observationValidInd"]

        result = sfms_hourly_mapper([flagged, _make_raw_hourly(200)])

        assert [hourly.code for hourly in result] == expected_codes

    def test_keeps_each_stations_latest_reading(self):
        later = TEST_FOR_DATETIME + timedelta(minutes=30)
        raw_hourlies = [
            _make_raw_hourly(100, hour_of_interest=later, temperature=2.0),
            _make_raw_hourly(100, temperature=1.0),
            _make_raw_hourly(200, temperature=3.0),
        ]

        result = sfms_hourly_mapper(raw_hourlies)

        assert [(hourly.code, hourly.temperature) for hourly in result] == [(100, 2.0), (200, 3.0)]

    def test_keeps_the_last_edit_of_a_reading(self):
        raw_hourlies = [
            _make_raw_hourly(100, lastEntityUpdateTimestamp=2, temperature=2.0),
            _make_raw_hourly(100, lastEntityUpdateTimestamp=1, temperature=1.0),
        ]

        result = sfms_hourly_mapper(raw_hourlies)

        assert [hourly.temperature for hourly in result] == [2.0]

    def test_keeps_the_latest_valid_reading_when_a_later_one_is_invalid(self):
        later = TEST_FOR_DATETIME + timedelta(minutes=30)
        raw_hourlies = [
            _make_raw_hourly(100, temperature=1.0),
            _make_raw_hourly(
                100, hour_of_interest=later, temperature=99.0, observationValidInd=False
            ),
        ]

        result = sfms_hourly_mapper(raw_hourlies)

        assert [hourly.temperature for hourly in result] == [1.0]

    def test_maps_actual_with_all_weather_fields(self):
        raw = _make_raw_hourly(
            100,
            hour_of_interest=TEST_FOR_DATETIME,
        )

        result = sfms_hourly_mapper([raw])

        assert len(result) == 1
        assert isinstance(result[0], SFMSHourly)
        assert result[0].for_datetime == TEST_FOR_DATETIME
