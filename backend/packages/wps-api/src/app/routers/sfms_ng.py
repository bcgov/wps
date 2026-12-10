"""daily and hourly raster downloads and point sampling for SFMS NG."""

import asyncio
import logging
import math
from datetime import date as Date
from datetime import datetime, time, timezone
from enum import StrEnum
from typing import Annotated, Literal

from botocore.exceptions import ClientError
from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response
from pydantic import BaseModel, Field, ValidationError
from wps_sfms.sfmsng_raster_addresser import SFMSNGRasterAddresser
from wps_shared.geospatial.wps_dataset import WPSDataset
from wps_shared.run_type import RunType
from wps_shared.sfms.cadence import HOURLY_CADENCE
from wps_shared.sfms.raster_addresser import (
    FBPParameter,
    FWIParameter,
    SFMSInterpolatedWeatherParameter,
)
from wps_shared.utils.s3_client import S3Client, get_s3_client

from app.routers.object_store_proxy import _proxy

logger = logging.getLogger(__name__)
router = APIRouter()
daily_router = APIRouter(prefix="/daily", tags=["SFMS Daily rasters"])
hourly_router = APIRouter(prefix="/hourly", tags=["SFMS Hourly rasters"])
_addresser = SFMSNGRasterAddresser()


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
SharedS3Client = Annotated[S3Client, Depends(get_s3_client)]
ForDate = Annotated[Date, Path(description="Target date of the raster", examples=["2026-10-13"])]
Hour = Annotated[int, Path(ge=0, le=23, description="Target hour in UTC", examples=[20])]
Latitude = Annotated[float, Query(ge=-90, le=90, description="Latitude in WGS84", examples=[49.0])]
Longitude = Annotated[
    float, Query(ge=-180, le=180, description="Longitude in WGS84", examples=[-123.0])
]
RequestedRunType = Annotated[
    RunType,
    Query(
        description="Run type query parameter for the modernized SFMS. Defaults to actual.",
        examples=["actual", "forecast"],
    ),
]
HourlyRunType = Annotated[
    Literal["actual"], Query(description="Hourly output supports actuals only")
]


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


class DailyFWIValuesResponse(DailyPointResponse):
    ffmc: float | None
    dmc: float | None
    dc: float | None
    isi: float | None
    bui: float | None
    fwi: float | None
    danger_rating: float | None


class DailyFBPValuesResponse(DailyPointResponse):
    sfc: float | None
    ros: float | None
    hfi: float | None
    tfc: float | None
    cfb: float | None
    fire_area_30min: float | None
    fmc: float | None


class DailyWeatherValuesResponse(DailyPointResponse, WeatherValues):
    grass_curing: float | None


class HourlyPointResponse(BaseModel):
    date: Date = Field(description="UTC date of the sampled rasters")
    hour: int = Field(description="UTC hour of the sampled rasters", ge=0, le=23)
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


class HourlyWeatherValuesResponse(HourlyPointResponse, WeatherValues):
    pass


class _ManifestInputs(BaseModel):
    static_rasters: dict[str, str] = Field(default_factory=dict)


class _RunManifest(BaseModel):
    # only parse the fields needed for reading, without constructing the pipeline's writer
    version: Literal[1]
    status: Literal["running", "success", "failed"]
    for_date: Date
    run_type: RunType
    input: _ManifestInputs = Field(default_factory=_ManifestInputs)


_SOURCE_DESCRIPTION = """
Source system: modernized SFMS. Select actuals or forecasts with `run_type`.
The date identifies the target day, not the time the forecast was issued.
Daily output rasters can be overwritten by later runs and are not an atomic snapshot.
FMC is shared by date across actual and forecast runs. Grass curing is the archived
input recorded by the latest successful run for the requested date and run type.
Grass curing is unavailable if that run has no recorded archived input.
"""
_DOWNLOAD_DESCRIPTION = (
    _SOURCE_DESCRIPTION
    + """
Download the original GeoTIFF. Supports HTTP range requests with a 206 response.
"""
)
_VALUE_DESCRIPTION = (
    _SOURCE_DESCRIPTION
    + """
Sample the raster at a WGS84 coordinate supplied through the `lat` and `lon` query
parameters. Nodata and points outside the extent return `value: null`. A 404 means
the raster or required archived input is unavailable.
"""
)
_VALUES_DESCRIPTION = (
    _SOURCE_DESCRIPTION
    + """
`/values` samples all parameters in this family at one WGS84 coordinate supplied
through the `lat` and `lon` query parameters. Each parameter is null on nodata or
outside its raster extent. A missing required raster returns 404 for the entire request.
"""
)
_HOURLY_SOURCE_DESCRIPTION = """
Source system: modernized SFMS hourly actuals. The date and hour identify the target
UTC hour. Only run_type=actual is supported. Weather may be available before FWI,
which requires daily BUI. Rasters can be overwritten by later runs and requests do
not provide an atomic snapshot or require a successful run manifest.
"""
_HOURLY_DOWNLOAD_DESCRIPTION = (
    _HOURLY_SOURCE_DESCRIPTION
    + """
Download the original GeoTIFF. Supports HTTP range requests with a 206 response.
"""
)
_HOURLY_VALUE_DESCRIPTION = (
    _HOURLY_SOURCE_DESCRIPTION
    + """
Sample at a WGS84 coordinate supplied through lat and lon. Nodata, nonfinite values,
and points outside the extent return null. Missing rasters return 404.
"""
)
_HOURLY_VALUES_DESCRIPTION = (
    _HOURLY_VALUE_DESCRIPTION
    + """
Sample all parameters in the family. Any missing raster returns 404 for the entire request.
"""
)
_ERROR_RESPONSES = {
    404: {"description": "Raster or required archived input not found"},
    422: {"description": "Invalid date, parameter, run type, or coordinates"},
    502: {"description": "Object store error or malformed run manifest"},
}
_RASTER_RESPONSES = {
    **_ERROR_RESPONSES,
    200: {"description": "GeoTIFF raster", "content": {"image/tiff": {}}},
    206: {"description": "GeoTIFF byte range", "content": {"image/tiff": {}}},
    403: {"description": "Object store denied access to the raster"},
}


def _validate_hourly_run_type(run_type: HourlyRunType = "actual") -> RunType:
    return RunType(run_type)


def _object_store_error(error: ClientError) -> HTTPException:
    code = error.response["Error"]["Code"]
    status = 404 if code in ("NoSuchKey", "404", "NotFound") else 502
    return HTTPException(status_code=status, detail=f"Object store error: {code}")


async def _read_object(s3_client: S3Client, key: str) -> bytes:
    try:
        return await s3_client.read_object(key)
    except ClientError as error:
        raise _object_store_error(error) from error


async def _sample_raster_value(
    s3_client: S3Client, key: str, lat: float, lon: float
) -> float | None:
    logger.info("Sampling raster at (%s, %s) from %s", lat, lon, key)
    raster_bytes = await _read_object(s3_client, key)
    with WPSDataset.from_bytes(raster_bytes) as dataset:
        value = dataset.extract_value_at_point(lat, lon)
    return value if value is not None and math.isfinite(value) else None


async def _grass_curing_key(s3_client: S3Client, for_date: Date, run_type: RunType) -> str:
    prefix = _addresser.get_run_manifest_prefix(run_type, for_date)
    try:
        keys = [key async for key in s3_client.iter_keys(prefix) if key.endswith(".json")]
    except ClientError as error:
        raise _object_store_error(error) from error

    # fixed width UTC filenames sort by run datetime, including across listing pages
    for key in sorted(keys, reverse=True):
        body = await _read_object(s3_client, key)
        try:
            manifest = _RunManifest.model_validate_json(body)
        except ValidationError as error:
            raise HTTPException(status_code=502, detail="Malformed SFMS NG run manifest") from error
        if manifest.for_date != for_date or manifest.run_type != run_type:
            raise HTTPException(
                status_code=502, detail="SFMS NG run manifest does not match its key"
            )
        if manifest.status != "success":
            continue
        grass_curing = manifest.input.static_rasters.get("grass_curing")
        if grass_curing:
            return grass_curing
        break

    raise HTTPException(status_code=404, detail="Archived grass curing input not found")


async def _daily_raster_key(
    s3_client: S3Client, for_date: Date, parameter: DailyParameter, run_type: RunType
) -> str:
    target_datetime = datetime.combine(for_date, time(), tzinfo=timezone.utc)
    if parameter == DailyWeatherParameter.GRASS_CURING:
        return await _grass_curing_key(s3_client, for_date, run_type)
    if parameter == DailyFBPParameter.FMC:
        return _addresser.get_fmc_key(for_date)
    if parameter == DailyFWIParameter.DANGER_RATING:
        return _addresser.get_danger_rating_key(target_datetime, run_type)
    if isinstance(parameter, DailyFWIParameter):
        return _addresser.get_index_key(target_datetime, FWIParameter(parameter.value), run_type)
    if isinstance(parameter, DailyFBPParameter):
        return _addresser.get_fbp_key(target_datetime, FBPParameter(parameter.value), run_type)
    return _addresser.get_weather_key(
        target_datetime, SFMSInterpolatedWeatherParameter(parameter.value), run_type
    )


async def _daily_sample_value(
    s3_client: S3Client,
    for_date: Date,
    parameter: DailyParameter,
    run_type: RunType,
    lat: float,
    lon: float,
) -> float | None:
    key = await _daily_raster_key(s3_client, for_date, parameter, run_type)
    return await _sample_raster_value(s3_client, key, lat, lon)


async def _daily_value_response(s3_client, for_date, parameter, run_type, lat, lon):
    value = await _daily_sample_value(s3_client, for_date, parameter, run_type, lat, lon)
    return DailyValueResponse(
        date=for_date,
        run_type=run_type,
        parameter=parameter.value,
        latitude=lat,
        longitude=lon,
        value=value,
    )


async def _daily_values_response(s3_client, for_date, parameters, run_type, lat, lon):
    values = await asyncio.gather(
        *(_daily_sample_value(s3_client, for_date, p, run_type, lat, lon) for p in parameters)
    )
    return {
        "date": for_date,
        "run_type": run_type,
        "latitude": lat,
        "longitude": lon,
        **{parameter.value: value for parameter, value in zip(parameters, values)},
    }


async def _daily_download_raster(request, s3_client, for_date, parameter, run_type):
    key = await _daily_raster_key(s3_client, for_date, parameter, run_type)
    logger.info("Streaming %s %s raster: %s", run_type.value, parameter.value, key)
    return await _proxy(key, request.headers.get("range"), s3_client.stream)


def _hourly_raster_key(for_date: Date, hour: int, parameter: HourlyParameter) -> str:
    target = datetime.combine(for_date, time(hour=hour), tzinfo=timezone.utc)
    if isinstance(parameter, HourlyFWIParameter):
        return _addresser.get_index_key(
            target, FWIParameter(parameter.value), RunType.ACTUAL, HOURLY_CADENCE
        )
    return _addresser.get_weather_key(target, parameter, RunType.ACTUAL, HOURLY_CADENCE)


async def _hourly_value_response(s3_client, for_date, hour, parameter, lat, lon):
    value = await _sample_raster_value(
        s3_client, _hourly_raster_key(for_date, hour, parameter), lat, lon
    )
    return HourlyValueResponse(
        date=for_date,
        hour=hour,
        run_type=RunType.ACTUAL,
        latitude=lat,
        longitude=lon,
        parameter=parameter.value,
        value=value,
    )


async def _hourly_values_response(s3_client, for_date, hour, parameters, lat, lon):
    values = await asyncio.gather(
        *(
            _sample_raster_value(s3_client, _hourly_raster_key(for_date, hour, p), lat, lon)
            for p in parameters
        )
    )
    return {
        "date": for_date,
        "hour": hour,
        "run_type": RunType.ACTUAL,
        "latitude": lat,
        "longitude": lon,
        **{p.value: value for p, value in zip(parameters, values)},
    }


@daily_router.get(
    "/fwi/{for_date}/values",
    response_model=DailyFWIValuesResponse,
    responses=_ERROR_RESPONSES,
    summary="Get all daily FWI values at a point",
    description=_VALUES_DESCRIPTION,
)
async def get_daily_fwi_values(
    for_date: ForDate,
    lat: Latitude,
    lon: Longitude,
    s3_client: SharedS3Client,
    run_type: RequestedRunType = RunType.ACTUAL,
):
    return await _daily_values_response(s3_client, for_date, DailyFWIParameter, run_type, lat, lon)


@daily_router.get(
    "/fbp/{for_date}/values",
    response_model=DailyFBPValuesResponse,
    responses=_ERROR_RESPONSES,
    summary="Get all daily FBP values at a point",
    description=_VALUES_DESCRIPTION,
)
async def get_daily_fbp_values(
    for_date: ForDate,
    lat: Latitude,
    lon: Longitude,
    s3_client: SharedS3Client,
    run_type: RequestedRunType = RunType.ACTUAL,
):
    return await _daily_values_response(s3_client, for_date, DailyFBPParameter, run_type, lat, lon)


@daily_router.get(
    "/weather/{for_date}/values",
    response_model=DailyWeatherValuesResponse,
    responses=_ERROR_RESPONSES,
    summary="Get all daily weather input values at a point",
    description=_VALUES_DESCRIPTION,
)
async def get_daily_weather_values(
    for_date: ForDate,
    lat: Latitude,
    lon: Longitude,
    s3_client: SharedS3Client,
    run_type: RequestedRunType = RunType.ACTUAL,
):
    return await _daily_values_response(
        s3_client, for_date, DailyWeatherParameter, run_type, lat, lon
    )


@daily_router.get(
    "/fwi/{for_date}/{parameter}/value",
    response_model=DailyValueResponse,
    responses=_ERROR_RESPONSES,
    summary="Get a daily FWI value at a point",
    description=_VALUE_DESCRIPTION,
)
async def get_daily_fwi_value(
    for_date: ForDate,
    parameter: DailyFWIParameter,
    lat: Latitude,
    lon: Longitude,
    s3_client: SharedS3Client,
    run_type: RequestedRunType = RunType.ACTUAL,
):
    return await _daily_value_response(s3_client, for_date, parameter, run_type, lat, lon)


@daily_router.get(
    "/fbp/{for_date}/{parameter}/value",
    response_model=DailyValueResponse,
    responses=_ERROR_RESPONSES,
    summary="Get a daily FBP value at a point",
    description=_VALUE_DESCRIPTION,
)
async def get_daily_fbp_value(
    for_date: ForDate,
    parameter: DailyFBPParameter,
    lat: Latitude,
    lon: Longitude,
    s3_client: SharedS3Client,
    run_type: RequestedRunType = RunType.ACTUAL,
):
    return await _daily_value_response(s3_client, for_date, parameter, run_type, lat, lon)


@daily_router.get(
    "/weather/{for_date}/{parameter}/value",
    response_model=DailyValueResponse,
    responses=_ERROR_RESPONSES,
    summary="Get a daily weather input value at a point",
    description=_VALUE_DESCRIPTION,
)
async def get_daily_weather_value(
    for_date: ForDate,
    parameter: DailyWeatherParameter,
    lat: Latitude,
    lon: Longitude,
    s3_client: SharedS3Client,
    run_type: RequestedRunType = RunType.ACTUAL,
):
    return await _daily_value_response(s3_client, for_date, parameter, run_type, lat, lon)


@daily_router.get(
    "/fwi/{for_date}/{parameter}",
    response_class=Response,
    responses=_RASTER_RESPONSES,
    summary="Download a daily FWI raster",
    description=_DOWNLOAD_DESCRIPTION,
)
async def get_daily_fwi_raster(
    request: Request,
    for_date: ForDate,
    parameter: DailyFWIParameter,
    s3_client: SharedS3Client,
    run_type: RequestedRunType = RunType.ACTUAL,
):
    return await _daily_download_raster(request, s3_client, for_date, parameter, run_type)


@daily_router.get(
    "/fbp/{for_date}/{parameter}",
    response_class=Response,
    responses=_RASTER_RESPONSES,
    summary="Download a daily FBP raster",
    description=_DOWNLOAD_DESCRIPTION,
)
async def get_daily_fbp_raster(
    request: Request,
    for_date: ForDate,
    parameter: DailyFBPParameter,
    s3_client: SharedS3Client,
    run_type: RequestedRunType = RunType.ACTUAL,
):
    return await _daily_download_raster(request, s3_client, for_date, parameter, run_type)


@daily_router.get(
    "/weather/{for_date}/{parameter}",
    response_class=Response,
    responses=_RASTER_RESPONSES,
    summary="Download a daily weather input raster",
    description=_DOWNLOAD_DESCRIPTION,
)
async def get_daily_weather_raster(
    request: Request,
    for_date: ForDate,
    parameter: DailyWeatherParameter,
    s3_client: SharedS3Client,
    run_type: RequestedRunType = RunType.ACTUAL,
):
    return await _daily_download_raster(request, s3_client, for_date, parameter, run_type)


@hourly_router.get(
    "/fwi/{for_date}/{hour}/values",
    response_model=HourlyFWIValuesResponse,
    responses=_ERROR_RESPONSES,
    summary="Get hourly FWI values",
    description=_HOURLY_VALUES_DESCRIPTION,
)
async def get_hourly_fwi_values(
    for_date: ForDate,
    hour: Hour,
    lat: Latitude,
    lon: Longitude,
    s3_client: SharedS3Client,
):
    return await _hourly_values_response(s3_client, for_date, hour, HourlyFWIParameter, lat, lon)


@hourly_router.get(
    "/fwi/{for_date}/{hour}/{parameter}/value",
    response_model=HourlyValueResponse,
    responses=_ERROR_RESPONSES,
    summary="Get hourly FWI value",
    description=_HOURLY_VALUE_DESCRIPTION,
)
async def get_hourly_fwi_value(
    for_date: ForDate,
    hour: Hour,
    parameter: HourlyFWIParameter,
    lat: Latitude,
    lon: Longitude,
    s3_client: SharedS3Client,
):
    return await _hourly_value_response(s3_client, for_date, hour, parameter, lat, lon)


@hourly_router.get(
    "/fwi/{for_date}/{hour}/{parameter}",
    response_class=Response,
    responses=_RASTER_RESPONSES,
    summary="Download an hourly FWI raster",
    description=_HOURLY_DOWNLOAD_DESCRIPTION,
)
async def get_hourly_fwi_raster(
    request: Request,
    for_date: ForDate,
    hour: Hour,
    parameter: HourlyFWIParameter,
    s3_client: SharedS3Client,
):
    key = _hourly_raster_key(for_date, hour, parameter)
    return await _proxy(key, request.headers.get("range"), s3_client.stream)


@hourly_router.get(
    "/weather/{for_date}/{hour}/values",
    response_model=HourlyWeatherValuesResponse,
    responses=_ERROR_RESPONSES,
    summary="Get hourly weather values",
    description=_HOURLY_VALUES_DESCRIPTION,
)
async def get_hourly_weather_values(
    for_date: ForDate,
    hour: Hour,
    lat: Latitude,
    lon: Longitude,
    s3_client: SharedS3Client,
):
    return await _hourly_values_response(
        s3_client, for_date, hour, SFMSInterpolatedWeatherParameter, lat, lon
    )


@hourly_router.get(
    "/weather/{for_date}/{hour}/{parameter}/value",
    response_model=HourlyValueResponse,
    responses=_ERROR_RESPONSES,
    summary="Get hourly weather value",
    description=_HOURLY_VALUE_DESCRIPTION,
)
async def get_hourly_weather_value(
    for_date: ForDate,
    hour: Hour,
    parameter: SFMSInterpolatedWeatherParameter,
    lat: Latitude,
    lon: Longitude,
    s3_client: SharedS3Client,
):
    return await _hourly_value_response(s3_client, for_date, hour, parameter, lat, lon)


@hourly_router.get(
    "/weather/{for_date}/{hour}/{parameter}",
    response_class=Response,
    responses=_RASTER_RESPONSES,
    summary="Download an hourly weather raster",
    description=_HOURLY_DOWNLOAD_DESCRIPTION,
)
async def get_hourly_weather_raster(
    request: Request,
    for_date: ForDate,
    hour: Hour,
    parameter: SFMSInterpolatedWeatherParameter,
    s3_client: SharedS3Client,
):
    key = _hourly_raster_key(for_date, hour, parameter)
    return await _proxy(key, request.headers.get("range"), s3_client.stream)


router.include_router(daily_router)
router.include_router(hourly_router, dependencies=[Depends(_validate_hourly_run_type)])
