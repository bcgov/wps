"""parameter types and response models for the SFMS NG raster API."""

from datetime import date as Date
from datetime import datetime as DateTime
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, Field
from wps_shared.run_type import RunType
from wps_shared.sfms.raster_addresser import SFMSInterpolatedWeatherParameter


class DailyFWIParameter(StrEnum):
    FFMC = "ffmc"
    DMC = "dmc"
    DC = "dc"
    ISI = "isi"
    BUI = "bui"
    FWI = "fwi"
    DANGER_RATING = "danger_rating"


class DailyFBPParameter(StrEnum):
    SFC = "sfc"
    ROS = "ros"
    HFI = "hfi"
    TFC = "tfc"
    CFB = "cfb"
    FIRE_AREA_30MIN = "fire_area_30min"
    FMC = "fmc"
    IGNITION_PROBABILITY = "ignition_probability"


class DailyWeatherParameter(StrEnum):
    TEMPERATURE = "temperature"
    RELATIVE_HUMIDITY = "relative_humidity"
    WIND_SPEED = "wind_speed"
    WIND_DIRECTION = "wind_direction"
    PRECIPITATION = "precipitation"
    GRASS_CURING = "grass_curing"


class HourlyFWIParameter(StrEnum):
    FFMC = "ffmc"
    ISI = "isi"
    FWI = "fwi"


DailyParameter = DailyFWIParameter | DailyFBPParameter | DailyWeatherParameter
HourlyParameter = HourlyFWIParameter | SFMSInterpolatedWeatherParameter


class WeatherValues(BaseModel):
    temperature: float | None
    relative_humidity: float | None
    wind_speed: float | None
    wind_direction: float | None
    precipitation: float | None


class DailyPointResponse(BaseModel):
    date: Date = Field(description="Target date of the sampled rasters")
    run_type: RunType = Field(description="Requested modernized SFMS run type")
    latitude: float = Field(description="Latitude supplied in the request")
    longitude: float = Field(description="Longitude supplied in the request")


class DailyValueResponse(DailyPointResponse):
    parameter: str = Field(description="Sampled parameter")
    value: float | None = Field(description="Raster value, or null on nodata or outside the extent")


_UNAVAILABLE_DESCRIPTION = (
    "Parameters whose raster or required archived input is unavailable for the target. "
    "They are null in the response. A null value for a parameter not listed here means its "
    "raster exists but has no valid value at the requested coordinate."
)


class DailyFWIValuesResponse(DailyPointResponse):
    ffmc: float | None
    dmc: float | None
    dc: float | None
    isi: float | None
    bui: float | None
    fwi: float | None
    danger_rating: float | None
    unavailable: list[DailyFWIParameter] = Field(description=_UNAVAILABLE_DESCRIPTION)


class DailyFBPValuesResponse(DailyPointResponse):
    sfc: float | None
    ros: float | None
    hfi: float | None
    tfc: float | None
    cfb: float | None
    fire_area_30min: float | None
    fmc: float | None
    ignition_probability: float | None
    unavailable: list[DailyFBPParameter] = Field(description=_UNAVAILABLE_DESCRIPTION)


class DailyWeatherValuesResponse(DailyPointResponse, WeatherValues):
    grass_curing: float | None
    unavailable: list[DailyWeatherParameter] = Field(description=_UNAVAILABLE_DESCRIPTION)


class HourlyPointResponse(BaseModel):
    datetime: DateTime = Field(
        description="Target raster hour in UTC",
        examples=["2026-10-13T20:00:00Z"],
    )
    run_type: Literal[RunType.ACTUAL]
    latitude: float
    longitude: float


class HourlyValueResponse(HourlyPointResponse):
    parameter: str
    value: float | None


class HourlyFWIValuesResponse(HourlyPointResponse):
    ffmc: float | None
    isi: float | None
    fwi: float | None
    unavailable: list[HourlyFWIParameter] = Field(description=_UNAVAILABLE_DESCRIPTION)


class HourlyWeatherValuesResponse(HourlyPointResponse, WeatherValues):
    """Hourly weather samples with UTC hour and point metadata."""

    unavailable: list[SFMSInterpolatedWeatherParameter] = Field(
        description=_UNAVAILABLE_DESCRIPTION
    )
