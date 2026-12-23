"""parameter types and response models for the SFMS NG raster API."""

from collections.abc import Iterable
from datetime import date as Date
from datetime import datetime as DateTime
from enum import Enum, StrEnum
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
    temperature: float | None = Field(description="Temperature, °C")
    relative_humidity: float | None = Field(
        ge=0, le=100, description="Relative humidity, % from 0 to 100"
    )
    wind_speed: float | None = Field(description="Wind speed, km/h")
    wind_direction: float | None = Field(description="Direction the wind blows from, degrees")
    precipitation: float | None = Field(ge=0, description="Precipitation, mm")


class DailyPointResponse(BaseModel):
    date: Date = Field(description="Target date of the sampled rasters")
    run_type: RunType = Field(description="Requested modernized SFMS run type")
    latitude: float = Field(description="Latitude supplied in the request")
    longitude: float = Field(description="Longitude supplied in the request")


class DailyValueResponse(DailyPointResponse):
    parameter: str = Field(description="Sampled parameter")
    value: float | None = Field(description="Raster value, or null on nodata or outside the extent")


def _unavailable_description(parameters: Iterable[Enum]) -> str:
    names = ", ".join(f"`{parameter.value}`" for parameter in parameters)
    return (
        f"Names of the parameter fields in this response ({names}) whose raster or required "
        "archived input is unavailable for the target. They are null in the response. A null "
        "value for a parameter not listed here means its raster exists but has no valid value "
        "at the requested coordinate."
    )


# wording follows Natural Resources Canada's description of the FWI System
_FFMC_DESCRIPTION = (
    "Fine Fuel Moisture Code, a numeric rating of the moisture content of litter and "
    "other cured fine fuels"
)
_ISI_DESCRIPTION = "Initial Spread Index, a numeric rating of the expected rate of fire spread"
_FWI_DESCRIPTION = "Fire Weather Index, a numeric rating of fire intensity"


class DailyFWIValuesResponse(DailyPointResponse):
    ffmc: float | None = Field(description=_FFMC_DESCRIPTION)
    dmc: float | None = Field(
        description="Duff Moisture Code, a numeric rating of the average moisture content "
        "of loosely compacted organic layers of moderate depth"
    )
    dc: float | None = Field(
        description="Drought Code, a numeric rating of the average moisture content of "
        "deep, compact organic layers"
    )
    isi: float | None = Field(ge=0, description=_ISI_DESCRIPTION)
    bui: float | None = Field(
        ge=0,
        description="Buildup Index, a numeric rating of the total amount of fuel "
        "available for combustion",
    )
    fwi: float | None = Field(ge=0, description=_FWI_DESCRIPTION)
    danger_rating: float | None = Field(
        ge=1, le=5, description="Fire danger rating class, a whole number from 1 to 5"
    )
    unavailable: list[DailyFWIParameter] = Field(
        description=_unavailable_description(DailyFWIParameter)
    )


class DailyFBPValuesResponse(DailyPointResponse):
    sfc: float | None = Field(ge=0, description="Surface fuel consumption, kg/m²")
    ros: float | None = Field(ge=0, description="Equilibrium head fire rate of spread, m/min")
    hfi: float | None = Field(ge=0, description="Head fire intensity, kW/m")
    tfc: float | None = Field(ge=0, description="Total fuel consumption, kg/m²")
    cfb: float | None = Field(
        ge=0, le=1, description="Crown fraction burned, a fraction from 0 to 1"
    )
    fire_area_30min: float | None = Field(
        ge=0, description="Elliptical fire area after 30 minutes, ha"
    )
    fmc: float | None = Field(
        ge=85, le=120, description="Foliar moisture content, % from 85 to 120"
    )
    ignition_probability: float | None = Field(
        ge=0, le=100, description="Probability of sustained flaming ignition, % from 0 to 100"
    )
    unavailable: list[DailyFBPParameter] = Field(
        description=_unavailable_description(DailyFBPParameter)
    )


class DailyWeatherValuesResponse(DailyPointResponse, WeatherValues):
    precipitation: float | None = Field(ge=0, description="24-hour precipitation, mm")
    grass_curing: float | None = Field(description="Grass curing, %")
    unavailable: list[DailyWeatherParameter] = Field(
        description=_unavailable_description(DailyWeatherParameter)
    )


class HourlyPointResponse(BaseModel):
    datetime: DateTime = Field(
        description="Target raster hour in UTC, in ISO 8601 format (`YYYY-MM-DDTHH:00:00Z`). "
        "Minutes and seconds are always zero.",
        examples=["2026-10-13T20:00:00Z"],
    )
    run_type: Literal[RunType.ACTUAL] = Field(description="Run type, always actual for hourly")
    latitude: float = Field(description="Latitude supplied in the request")
    longitude: float = Field(description="Longitude supplied in the request")


class HourlyValueResponse(HourlyPointResponse):
    parameter: str = Field(description="Sampled parameter")
    value: float | None = Field(description="Raster value, or null on nodata or outside the extent")


class HourlyFWIValuesResponse(HourlyPointResponse):
    ffmc: float | None = Field(description=_FFMC_DESCRIPTION)
    isi: float | None = Field(ge=0, description=_ISI_DESCRIPTION)
    fwi: float | None = Field(ge=0, description=_FWI_DESCRIPTION)
    unavailable: list[HourlyFWIParameter] = Field(
        description=_unavailable_description(HourlyFWIParameter)
    )


class HourlyWeatherValuesResponse(HourlyPointResponse, WeatherValues):
    """Hourly weather samples with UTC hour and point metadata."""

    precipitation: float | None = Field(ge=0, description="1-hour precipitation accumulation, mm")
    unavailable: list[SFMSInterpolatedWeatherParameter] = Field(
        description=_unavailable_description(SFMSInterpolatedWeatherParameter)
    )
