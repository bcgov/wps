import enum
import logging
import math
from datetime import datetime, timezone
from typing import Generator, List

from wps_shared.db.models.auto_spatial_advisory import RunTypeEnum
from wps_shared.db.models.forecasts import NoonForecast
from wps_shared.db.models.observations import HourlyActual
from wps_shared.schemas.fba import FireCenterStation, WFWXFireCentre
from wps_shared.schemas.morecast_v2 import (
    StationDailyFromWF1,
    WeatherDeterminate,
    WeatherIndeterminate,
)
from wps_shared.schemas.observations import WeatherReading
from wps_shared.schemas.sfms import SFMSDaily, SFMSHourly
from wps_shared.schemas.stations import (
    FireZone,
    StationFireCentre,
    WeatherStation,
    WeatherStationGroup,
    WeatherStationGroupMember,
    WFWXWeatherStation,
)

from wps_wf1.ecodivisions.ecodivision_seasons import EcodivisionSeasons
from wps_wf1.util import (
    compute_dewpoint,
    get_zone_code_prefix,
    is_station_fire_zone_valid,
    is_station_valid,
)
from wps_wf1.validation import get_valid_flags

logger = logging.getLogger(__name__)


class WF1RecordTypeEnum(enum.Enum):
    ACTUAL = "ACTUAL"
    FORECAST = "FORECAST"
    MANUAL = "MANUAL"


WF1_RECORD_TYPE_IDS = frozenset(record_type.value for record_type in WF1RecordTypeEnum)


def parse_wf1_datetime(raw_daily: dict) -> datetime:
    return datetime.fromtimestamp(raw_daily.get("weatherTimestamp") / 1000, tz=timezone.utc)


def parse_sfms_run_type(raw_daily: dict) -> RunTypeEnum:
    record_type_id = (raw_daily.get("recordType") or {}).get("id")
    if record_type_id == WF1RecordTypeEnum.FORECAST.value:
        return RunTypeEnum.forecast
    return RunTypeEnum.actual


def construct_zone_code(station: any):
    """Constructs the 2-character zone code for a weather station, using the station's
    zone.alias integer value, prefixed by the fire centre-to-letter mapping.
    """
    if station is None or station["zone"] is None or station["fireCentre"] is None:
        return None
    fire_centre_id = station["fireCentre"]["id"]
    zone_alias = station["zone"]["alias"]
    if fire_centre_id is None or zone_alias is None:
        return None
    if get_zone_code_prefix(fire_centre_id) is None:
        return None
    zone_code = get_zone_code_prefix(fire_centre_id) + str(zone_alias)
    return zone_code


def parse_hourly(hourly) -> WeatherReading:
    """Transform from the raw hourly json object returned by wf1, to our hourly object."""
    timestamp = datetime.fromtimestamp(
        int(hourly["weatherTimestamp"]) / 1000, tz=timezone.utc
    ).isoformat()
    return WeatherReading(
        datetime=timestamp,
        temperature=hourly.get("temperature", None),
        relative_humidity=hourly.get("relativeHumidity", None),
        dewpoint=compute_dewpoint(hourly.get("temperature"), hourly.get("relativeHumidity")),
        wind_speed=hourly.get("windSpeed", None),
        wind_direction=hourly.get("windDirection", None),
        barometric_pressure=hourly.get("barometricPressure", None),
        precipitation=hourly.get("precipitation", None),
        ffmc=hourly.get("fineFuelMoistureCode", None),
        isi=hourly.get("initialSpreadIndex", None),
        fwi=hourly.get("fireWeatherIndex", None),
        observation_valid=hourly.get("observationValidInd"),
        observation_valid_comment=hourly.get("observationValidComment"),
    )


def parse_hourly_actual(station_code: int, hourly):
    """Transform from the raw hourly json object returned by wf1, to our hour actual object."""
    timestamp = datetime.fromtimestamp(
        int(hourly["weatherTimestamp"]) / 1000, tz=timezone.utc
    ).isoformat()
    hourly_actual = HourlyActual(
        weather_date=timestamp,
        station_code=station_code,
        temperature=hourly.get("temperature", math.nan),
        relative_humidity=hourly.get("relativeHumidity", math.nan),
        dewpoint=compute_dewpoint(hourly.get("temperature"), hourly.get("relativeHumidity")),
        wind_speed=hourly.get("windSpeed", math.nan),
        wind_direction=hourly.get("windDirection", math.nan),
        precipitation=hourly.get("precipitation", math.nan),
        ffmc=hourly.get("fineFuelMoistureCode", None),
        isi=hourly.get("initialSpreadIndex", None),
        fwi=hourly.get("fireWeatherIndex", None),
    )
    temp_valid, rh_valid, wdir_valid, wspeed_valid, precip_valid = get_valid_flags(hourly_actual)
    hourly_actual.temp_valid = temp_valid
    hourly_actual.rh_valid = rh_valid
    hourly_actual.wdir_valid = wdir_valid
    hourly_actual.wspeed_valid = wspeed_valid
    hourly_actual.precip_valid = precip_valid

    observation_valid = hourly.get("observationValidInd")
    observation_valid_comment = hourly.get("observationValidComment")
    if observation_valid is None or bool(observation_valid) is False:
        logger.warning(
            "Invalid hourly received from WF1 API for station code %s at time %s: %s",
            station_code,
            hourly_actual.weather_date,
            observation_valid_comment,
        )

    is_obs_invalid = (
        not temp_valid and not rh_valid and not wdir_valid and not wspeed_valid and not precip_valid
    )

    if is_obs_invalid:
        logger.error(
            "Hourly actual not written to DB for station code %s at time %s: %s",
            station_code,
            hourly_actual.weather_date,
            observation_valid_comment,
        )

    # don't write the HourlyActual to our database if every value is invalid. If even one
    # weather variable observed is valid, write the HourlyActual to DB.
    return None if is_obs_invalid else hourly_actual


def parse_noon_forecast(station_code, forecast) -> NoonForecast:
    """Transform from the raw forecast json object returned by wf1, to our noon forecast object."""
    timestamp = datetime.fromtimestamp(
        int(forecast["weatherTimestamp"]) / 1000, tz=timezone.utc
    ).isoformat()
    noon_forecast = NoonForecast(
        weather_date=timestamp,
        created_at=datetime.now(tz=timezone.utc),
        wfwx_update_date=forecast.get("updateDate", None),
        station_code=station_code,
        temperature=forecast.get("temperature", math.nan),
        relative_humidity=forecast.get("relativeHumidity", math.nan),
        wind_speed=forecast.get("windSpeed", math.nan),
        wind_direction=forecast.get("windDirection", math.nan),
        precipitation=forecast.get("precipitation", math.nan),
        gc=forecast.get("grasslandCuring", math.nan),
        ffmc=forecast.get("fineFuelMoistureCode", math.nan),
        dmc=forecast.get("duffMoistureCode", math.nan),
        dc=forecast.get("droughtCode", math.nan),
        isi=forecast.get("initialSpreadIndex", math.nan),
        bui=forecast.get("buildUpIndex", math.nan),
        fwi=forecast.get("fireWeatherIndex", math.nan),
    )
    temp_valid, rh_valid, wdir_valid, wspeed_valid, precip_valid = get_valid_flags(noon_forecast)
    noon_forecast.temp_valid = temp_valid
    noon_forecast.rh_valid = rh_valid
    noon_forecast.wdir_valid = wdir_valid
    noon_forecast.wspeed_valid = wspeed_valid
    noon_forecast.precip_valid = precip_valid
    return noon_forecast


def parse_station(station, eco_division: EcodivisionSeasons) -> WeatherStation:
    """Transform from the json object returned by wf1, to our station object."""
    core_seasons = eco_division.get_core_seasons()
    ecodiv_name = eco_division.get_ecodivision_name(
        station["stationCode"], station["latitude"], station["longitude"]
    )
    return WeatherStation(
        zone_code=construct_zone_code(station),
        code=station["stationCode"],
        name=station["displayLabel"],
        lat=station["latitude"],
        long=station["longitude"],
        ecodivision_name=ecodiv_name,
        core_season=core_seasons[ecodiv_name]["core_season"],
        elevation=station["elevation"],
        wfwx_station_uuid=station["id"],
    )


async def station_list_mapper(raw_stations: Generator[dict, None, None]):
    """Maps raw stations to WeatherStation list"""
    stations = []
    # Iterate through "raw" station data.
    async for raw_station in raw_stations:
        # If the station is valid, add it to our list of stations.
        if is_station_valid(raw_station):
            stations.append(
                WeatherStation(
                    code=raw_station["stationCode"],
                    name=raw_station["displayLabel"],
                    lat=raw_station["latitude"],
                    long=raw_station["longitude"],
                )
            )
    return stations


def unique_weather_stations_mapper(stations) -> List[WeatherStationGroupMember]:
    all_stations = weather_stations_mapper(stations)
    unique_stations = []
    stations_added = set()

    for station in all_stations:
        if station.station_code not in stations_added:
            unique_stations.append(station)
            stations_added.add(station.station_code)

    return unique_stations


async def weather_station_group_mapper(
    raw_station_groups_by_owner: Generator[dict, None, None],
) -> List[WeatherStationGroup]:
    """Maps raw weather station groups to WeatherStationGroup"""
    weather_station_groups = []
    async for raw_group in raw_station_groups_by_owner:
        weather_station_groups.append(
            WeatherStationGroup(
                display_label=raw_group["displayLabel"],
                group_description=raw_group["groupDescription"],
                group_owner_user_guid=raw_group["groupOwnerUserGuid"],
                group_owner_user_id=raw_group["groupOwnerUserId"],
                id=raw_group["id"],
            )
        )

    return weather_station_groups


def weather_stations_mapper(stations) -> List[WeatherStationGroupMember]:
    mapped_stations = []
    for item in stations:
        station = item["station"]
        fire_zone = (
            FireZone(
                id=station["zone"]["id"],
                display_label=station["zone"]["displayLabel"],
                fire_centre=station["zone"]["fireCentre"],
            )
            if station["zone"] is not None
            else None
        )
        weather_station = WeatherStationGroupMember(
            id=station["id"],
            display_label=station["displayLabel"],
            fire_centre=StationFireCentre(
                id=station["fireCentre"]["id"], display_label=station["fireCentre"]["displayLabel"]
            ),
            fire_zone=fire_zone,
            station_code=station["stationCode"],
            station_status=station["stationStatus"]["id"],
            elevation=station.get("elevation"),
        )
        mapped_stations.append(weather_station)

    return mapped_stations


async def wfwx_station_list_mapper(
    raw_stations: Generator[dict, None, None],
) -> List[WFWXWeatherStation]:
    """Maps raw stations to WFWXWeatherStation list"""
    stations = []
    # Iterate through "raw" station data.
    async for raw_station in raw_stations:
        # If the station is valid, add it to our list of stations.
        if is_station_valid(raw_station):
            stations.append(
                WFWXWeatherStation(
                    wfwx_id=raw_station["id"],
                    code=raw_station["stationCode"],
                    latitude=raw_station["latitude"],
                    longitude=raw_station["longitude"],
                    elevation=raw_station["elevation"],
                    name=raw_station["displayLabel"],
                    zone_code=construct_zone_code(raw_station),
                )
            )
    return stations


async def fire_center_mapper(raw_stations: Generator[dict, None, None]):
    """Maps raw stations to their respective fire centers."""
    fire_centers = {}
    # Iterate through "raw" station data.
    async for raw_station in raw_stations:
        # If the station is valid, add it to our list of stations.
        if is_station_valid(raw_station) and is_station_fire_zone_valid(raw_station):
            raw_fire_center = raw_station["fireCentre"]
            fire_center_id = raw_fire_center["id"]
            station = FireCenterStation(
                code=raw_station["stationCode"],
                name=raw_station["displayLabel"],
                zone=construct_zone_code(raw_station),
            )

            fire_center = fire_centers.get(fire_center_id, None)
            if fire_center is None:
                fire_centers[fire_center_id] = WFWXFireCentre(
                    id=str(raw_fire_center["id"]),
                    name=raw_fire_center["displayLabel"],
                    stations=[station],
                )
            else:
                fire_center.stations.append(station)
    return fire_centers


async def dailies_list_mapper(
    raw_dailies: Generator[dict, None, None], record_type: WF1RecordTypeEnum
):
    """Maps raw dailies for list of StationDailyFromWF1 objects"""
    wf1_dailies: List[StationDailyFromWF1] = []
    async for raw_daily in raw_dailies:
        if (
            is_station_valid(raw_daily.get("stationData"))
            and raw_daily.get("recordType").get("id") == record_type.value
        ):
            wf1_dailies.append(
                StationDailyFromWF1(
                    created_by=raw_daily.get("createdBy"),
                    forecast_id=raw_daily.get("id"),
                    station_code=raw_daily.get("stationData").get("stationCode"),
                    station_name=raw_daily.get("stationData").get("displayLabel"),
                    utcTimestamp=datetime.fromtimestamp(
                        raw_daily.get("weatherTimestamp") / 1000, tz=timezone.utc
                    ),
                    temperature=raw_daily.get("temperature"),
                    relative_humidity=raw_daily.get("relativeHumidity"),
                    precipitation=raw_daily.get("precipitation"),
                    wind_direction=raw_daily.get("windDirection"),
                    wind_speed=raw_daily.get("windSpeed"),
                )
            )
    return wf1_dailies


def is_sfms_daily(raw_daily: dict) -> bool:
    station_data = raw_daily.get("stationData")
    if station_data is None:
        return False

    station_status_id = station_data.get("stationStatus", {}).get("id")
    record_type_id = (raw_daily.get("recordType") or {}).get("id")
    return (
        is_station_valid(station_data)
        and station_status_id == "ACTIVE"
        and record_type_id in WF1_RECORD_TYPE_IDS
    )


def is_sfms_hourly(raw_hourly: dict) -> bool:
    station_data = raw_hourly.get("stationData")
    if station_data is None:
        return False

    station_status_id = station_data.get("stationStatus", {}).get("id")
    # WF1 flags automated readings it rejects, e.g. a 99°C temperature from a faulty logger
    return (
        is_station_valid(station_data)
        and station_status_id == "ACTIVE"
        and raw_hourly.get("observationValidInd") is not False
    )


def sfms_daily_mapper(raw_dailies: List[dict]) -> List[SFMSDaily]:
    """Map eligible raw dailies of every record type to SFMS station weather objects."""
    sfms_dailies: List[SFMSDaily] = []
    for raw_daily in raw_dailies:
        station_data = raw_daily.get("stationData")
        if not is_sfms_daily(raw_daily):
            continue

        station_code = station_data.get("stationCode")
        run_type = parse_sfms_run_type(raw_daily)
        temperature = raw_daily.get("temperature")
        relative_humidity = raw_daily.get("relativeHumidity")
        dewpoint = raw_daily.get("dewPoint")
        if dewpoint is None:
            dewpoint = compute_dewpoint(temperature, relative_humidity)
        sfms_dailies.append(
            SFMSDaily(
                code=station_code,
                for_datetime=parse_wf1_datetime(raw_daily),
                run_type=run_type,
                lat=station_data.get("latitude"),
                lon=station_data.get("longitude"),
                elevation=station_data.get("elevation"),
                temperature=temperature,
                dewpoint=dewpoint,
                relative_humidity=relative_humidity,
                precipitation=raw_daily.get("precipitation"),
                wind_speed=raw_daily.get("windSpeed"),
                wind_direction=raw_daily.get("windDirection"),
                ffmc=raw_daily.get("fineFuelMoistureCode"),
                dmc=raw_daily.get("duffMoistureCode"),
                dc=raw_daily.get("droughtCode"),
                danger_rating=raw_daily.get("dangerForest"),
            )
        )
    return sfms_dailies


def sfms_hourly_mapper(raw_hourlies: List[dict]) -> List[SFMSHourly]:
    """Map eligible raw hourlies of every record type to SFMS station weather objects."""
    sfms_hourlies: List[SFMSHourly] = []
    for raw_hourly in raw_hourlies:
        station_data = raw_hourly.get("stationData")
        if not is_sfms_hourly(raw_hourly):
            continue

        station_code = station_data.get("stationCode")
        run_type = parse_sfms_run_type(raw_hourly)
        temperature = raw_hourly.get("temperature")
        relative_humidity = raw_hourly.get("relativeHumidity")
        dewpoint = raw_hourly.get("dewPoint")
        if dewpoint is None:
            dewpoint = compute_dewpoint(temperature, relative_humidity)
        sfms_hourlies.append(
            SFMSHourly(
                code=station_code,
                for_datetime=parse_wf1_datetime(raw_hourly),
                run_type=run_type,
                lat=station_data.get("latitude"),
                lon=station_data.get("longitude"),
                elevation=station_data.get("elevation"),
                temperature=temperature,
                dewpoint=dewpoint,
                relative_humidity=relative_humidity,
                precipitation=raw_hourly.get("precipitation"),
                wind_speed=raw_hourly.get("windSpeed"),
                wind_direction=raw_hourly.get("windDirection"),
                ffmc=raw_hourly.get("fineFuelMoistureCode"),
            )
        )
    return sfms_hourlies


async def weather_indeterminate_list_mapper(raw_dailies: Generator[dict, None, None]):
    """Maps raw dailies to weather indeterminate list"""
    observed_dailies = []
    forecasts = []
    async for raw_daily in raw_dailies:
        station_code = raw_daily.get("stationData").get("stationCode")
        station_name = raw_daily.get("stationData").get("displayLabel")
        latitude = raw_daily.get("stationData").get("latitude")
        longitude = raw_daily.get("stationData").get("longitude")
        utc_timestamp = datetime.fromtimestamp(
            raw_daily.get("weatherTimestamp") / 1000, tz=timezone.utc
        )
        precip = raw_daily.get("precipitation")
        rh = raw_daily.get("relativeHumidity")
        temp = raw_daily.get("temperature")
        wind_spd = raw_daily.get("windSpeed")
        wind_dir = raw_daily.get("windDirection")
        ffmc = raw_daily.get("fineFuelMoistureCode")
        dmc = raw_daily.get("duffMoistureCode")
        dc = raw_daily.get("droughtCode")
        isi = raw_daily.get("initialSpreadIndex")
        bui = raw_daily.get("buildUpIndex")
        fwi = raw_daily.get("fireWeatherIndex")
        dgr = raw_daily.get("dangerForest")
        gc = raw_daily.get("grasslandCuring")

        if is_station_valid(raw_daily.get("stationData")) and raw_daily.get("recordType").get(
            "id"
        ) in [WF1RecordTypeEnum.ACTUAL.value, WF1RecordTypeEnum.MANUAL.value]:
            observed_dailies.append(
                WeatherIndeterminate(
                    station_code=station_code,
                    station_name=station_name,
                    latitude=latitude,
                    longitude=longitude,
                    determinate=WeatherDeterminate.ACTUAL,
                    utc_timestamp=utc_timestamp,
                    temperature=temp,
                    relative_humidity=rh,
                    precipitation=precip,
                    wind_direction=wind_dir,
                    wind_speed=wind_spd,
                    fine_fuel_moisture_code=ffmc,
                    duff_moisture_code=dmc,
                    drought_code=dc,
                    initial_spread_index=isi,
                    build_up_index=bui,
                    fire_weather_index=fwi,
                    danger_rating=dgr,
                    grass_curing=gc,
                )
            )
        elif (
            is_station_valid(raw_daily.get("stationData"))
            and raw_daily.get("recordType").get("id") == WF1RecordTypeEnum.FORECAST.value
        ):
            forecasts.append(
                WeatherIndeterminate(
                    station_code=station_code,
                    station_name=station_name,
                    latitude=latitude,
                    longitude=longitude,
                    determinate=WeatherDeterminate.FORECAST,
                    utc_timestamp=utc_timestamp,
                    temperature=temp,
                    relative_humidity=rh,
                    precipitation=precip,
                    wind_direction=wind_dir,
                    wind_speed=wind_spd,
                    grass_curing=gc,
                )
            )
    return observed_dailies, forecasts
