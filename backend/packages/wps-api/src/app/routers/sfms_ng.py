"""daily and hourly raster downloads and point sampling for SFMS NG."""

import asyncio
import logging
from datetime import UTC, datetime, time
from datetime import date as Date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response
from wps_shared.run_type import RunType
from wps_shared.sfms.raster_addresser import SFMSInterpolatedWeatherParameter
from wps_shared.utils.s3_client import S3Client, get_s3_client

from app.routers.object_store_proxy import _proxy
from app.sfms.ng_raster_reader import (
    daily_raster_key,
    daily_sample_value,
    hourly_raster_key,
    sample_raster_value,
)
from app.sfms.ng_schema import (
    DailyFBPParameter,
    DailyFBPValuesResponse,
    DailyFWIParameter,
    DailyFWIValuesResponse,
    DailyValueResponse,
    DailyWeatherParameter,
    DailyWeatherValuesResponse,
    HourlyFWIParameter,
    HourlyFWIValuesResponse,
    HourlyValueResponse,
    HourlyWeatherValuesResponse,
)

logger = logging.getLogger(__name__)
router = APIRouter()
daily_router = APIRouter(prefix="/daily", tags=["SFMS Daily rasters"])
hourly_router = APIRouter(prefix="/hourly", tags=["SFMS Hourly rasters"])
SharedS3Client = Annotated[S3Client, Depends(get_s3_client)]
ForDate = Annotated[
    Date,
    Path(
        description="Target date of the raster, in ISO 8601 format (`YYYY-MM-DD`)",
        examples=["2026-10-13"],
    ),
]
HourlyForDate = Annotated[
    Date,
    Path(
        description="UTC calendar date of the target raster hour, in ISO 8601 format "
        "(`YYYY-MM-DD`)",
        examples=["2026-10-13"],
    ),
]
Hour = Annotated[
    int,
    Path(
        ge=0,
        le=23,
        description="Target whole hour in UTC, from `0` to `23`. Minutes and seconds are not accepted.",
        examples=[20],
    ),
]
Latitude = Annotated[float, Query(ge=-90, le=90, description="Latitude in WGS84", examples=[49.0])]
Longitude = Annotated[
    float, Query(ge=-180, le=180, description="Longitude in WGS84", examples=[-123.0])
]
RequestedRunType = Annotated[
    RunType,
    Query(
        description="Run type query parameter for the modernized SFMS. Defaults to `actual`.",
        examples=["actual", "forecast"],
    ),
]
HourlyRunType = Annotated[
    Literal["actual"], Query(description="Hourly output supports `actual` only")
]
_SOURCE_DESCRIPTION = """
Daily rasters from modernized SFMS. Select actuals or forecasts with `run_type`.
The date identifies the target day.
Daily output rasters can be overwritten by later runs and are not an atomic snapshot.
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
Sample at WGS84 `lat` and `lon`. Nodata, nonfinite samples, and points outside the
extent return null. Missing rasters or required archived inputs return 404.
"""
)
_VALUES_DESCRIPTION = (
    _SOURCE_DESCRIPTION
    + """
Sample all parameters in the family at WGS84 `lat` and `lon`. Missing rasters or
required archived inputs return null and are listed in `unavailable`. Nodata,
nonfinite samples, and points outside the extent return null without being listed in `unavailable`.
Returns 404 when every raster is missing.
"""
)
_HOURLY_SOURCE_DESCRIPTION = """
Hourly actuals from modernized SFMS. Supply `for_date` and `hour` in UTC.
Only `run_type=actual` is supported.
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
Sample at WGS84 `lat` and `lon`. Nodata, nonfinite samples, and points outside the
extent return null. Missing rasters return 404.
"""
)
_HOURLY_VALUES_DESCRIPTION = (
    _HOURLY_SOURCE_DESCRIPTION
    + """
Sample all parameters in the family at WGS84 `lat` and `lon`. Missing rasters return
null and are listed in `unavailable`. Nodata, nonfinite samples, and points outside
the extent return null without being listed in `unavailable`.
Returns 404 when every raster is missing. Other storage errors fail the request.
"""
)
_ERROR_RESPONSES = {
    404: {"description": "Raster or required archived input not found"},
    422: {"description": "Invalid date, parameter, run type, or coordinates"},
    502: {"description": "Upstream storage error or invalid data"},
}
_VALUES_ERROR_RESPONSES = {
    **_ERROR_RESPONSES,
    404: {"description": "No raster in this family was produced for the date"},
}
_HOURLY_ERROR_RESPONSES = {
    **_ERROR_RESPONSES,
    404: {"description": "Raster not found"},
    422: {"description": "Invalid date, hour, parameter, run type, or coordinates"},
}
_HOURLY_VALUES_ERROR_RESPONSES = {
    **_HOURLY_ERROR_RESPONSES,
    404: {"description": "No raster in this family was produced for the hour"},
}
_RASTER_RESPONSES = {
    **_ERROR_RESPONSES,
    200: {"description": "GeoTIFF raster", "content": {"image/tiff": {}}},
    206: {"description": "GeoTIFF byte range", "content": {"image/tiff": {}}},
    403: {"description": "Object store denied access to the raster"},
}
_HOURLY_RASTER_RESPONSES = {**_RASTER_RESPONSES, **_HOURLY_ERROR_RESPONSES}


def _validate_hourly_run_type(run_type: HourlyRunType = "actual") -> RunType:
    # validate and document the actual only query once for all hourly routes
    return RunType(run_type)


async def _daily_value_response(s3_client, for_date, parameter, run_type, lat, lon):
    value = await daily_sample_value(s3_client, for_date, parameter, run_type, lat, lon)
    return DailyValueResponse(
        date=for_date,
        run_type=run_type,
        parameter=parameter.value,
        latitude=lat,
        longitude=lon,
        value=value,
    )


def _collect_values(
    parameters,
    results,
    run_type,
    target,
    *,
    missing_detail="No raster in this family was produced for the date",
):
    values = {}
    unavailable = []
    for parameter, result in zip(parameters, results):
        if isinstance(result, HTTPException) and result.status_code == 404:
            # missing products can become available after the target is reprocessed
            logger.info(
                "No %s %s raster for %s: %s",
                run_type.value,
                parameter.value,
                target,
                result.detail,
            )
            values[parameter.value] = None
            unavailable.append(parameter)
        elif isinstance(result, BaseException):
            raise result
        else:
            values[parameter.value] = result
    if len(unavailable) == len(parameters):
        raise HTTPException(status_code=404, detail=missing_detail)
    return {**values, "unavailable": unavailable}


async def _daily_values_response(s3_client, for_date, parameters, run_type, lat, lon):
    values = await asyncio.gather(
        *(daily_sample_value(s3_client, for_date, p, run_type, lat, lon) for p in parameters),
        return_exceptions=True,
    )
    return {
        "date": for_date,
        "run_type": run_type,
        "latitude": lat,
        "longitude": lon,
        **_collect_values(parameters, values, run_type, for_date),
    }


async def _daily_download_raster(request, s3_client, for_date, parameter, run_type):
    key = await daily_raster_key(s3_client, for_date, parameter, run_type)
    logger.info("Streaming %s %s raster: %s", run_type.value, parameter.value, key)
    return await _proxy(key, request.headers.get("range"), s3_client.stream)


async def _hourly_download_raster(request, s3_client, for_date, hour, parameter):
    key = hourly_raster_key(for_date, hour, parameter)
    logger.info("Streaming hourly %s raster: %s", parameter.value, key)
    return await _proxy(key, request.headers.get("range"), s3_client.stream)


async def _hourly_value_response(s3_client, for_date, hour, parameter, lat, lon):
    value = await sample_raster_value(
        s3_client, hourly_raster_key(for_date, hour, parameter), lat, lon
    )
    return HourlyValueResponse(
        datetime=datetime.combine(for_date, time(hour=hour), tzinfo=UTC),
        run_type=RunType.ACTUAL,
        latitude=lat,
        longitude=lon,
        parameter=parameter.value,
        value=value,
    )


async def _hourly_values_response(s3_client, for_date, hour, parameters, lat, lon):
    values = await asyncio.gather(
        *(
            sample_raster_value(s3_client, hourly_raster_key(for_date, hour, p), lat, lon)
            for p in parameters
        ),
        return_exceptions=True,
    )
    return {
        "datetime": datetime.combine(for_date, time(hour=hour), tzinfo=UTC),
        "run_type": RunType.ACTUAL,
        "latitude": lat,
        "longitude": lon,
        **_collect_values(
            parameters,
            values,
            RunType.ACTUAL,
            f"{for_date}T{hour:02d}:00Z",
            missing_detail="No raster in this family was produced for the hour",
        ),
    }


@daily_router.get(
    "/fwi/{for_date}/values",
    response_model=DailyFWIValuesResponse,
    responses=_VALUES_ERROR_RESPONSES,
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
    responses=_VALUES_ERROR_RESPONSES,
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
    responses=_VALUES_ERROR_RESPONSES,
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
    responses=_HOURLY_VALUES_ERROR_RESPONSES,
    summary="Get hourly FWI values",
    description=_HOURLY_VALUES_DESCRIPTION,
)
async def get_hourly_fwi_values(
    for_date: HourlyForDate,
    hour: Hour,
    lat: Latitude,
    lon: Longitude,
    s3_client: SharedS3Client,
):
    return await _hourly_values_response(s3_client, for_date, hour, HourlyFWIParameter, lat, lon)


@hourly_router.get(
    "/fwi/{for_date}/{hour}/{parameter}/value",
    response_model=HourlyValueResponse,
    responses=_HOURLY_ERROR_RESPONSES,
    summary="Get hourly FWI value",
    description=_HOURLY_VALUE_DESCRIPTION,
)
async def get_hourly_fwi_value(
    for_date: HourlyForDate,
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
    responses=_HOURLY_RASTER_RESPONSES,
    summary="Download an hourly FWI raster",
    description=_HOURLY_DOWNLOAD_DESCRIPTION,
)
async def get_hourly_fwi_raster(
    request: Request,
    for_date: HourlyForDate,
    hour: Hour,
    parameter: HourlyFWIParameter,
    s3_client: SharedS3Client,
):
    return await _hourly_download_raster(request, s3_client, for_date, hour, parameter)


@hourly_router.get(
    "/weather/{for_date}/{hour}/values",
    response_model=HourlyWeatherValuesResponse,
    responses=_HOURLY_VALUES_ERROR_RESPONSES,
    summary="Get hourly weather values",
    description=_HOURLY_VALUES_DESCRIPTION,
)
async def get_hourly_weather_values(
    for_date: HourlyForDate,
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
    responses=_HOURLY_ERROR_RESPONSES,
    summary="Get hourly weather value",
    description=_HOURLY_VALUE_DESCRIPTION,
)
async def get_hourly_weather_value(
    for_date: HourlyForDate,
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
    responses=_HOURLY_RASTER_RESPONSES,
    summary="Download an hourly weather raster",
    description=_HOURLY_DOWNLOAD_DESCRIPTION,
)
async def get_hourly_weather_raster(
    request: Request,
    for_date: HourlyForDate,
    hour: Hour,
    parameter: SFMSInterpolatedWeatherParameter,
    s3_client: SharedS3Client,
):
    return await _hourly_download_raster(request, s3_client, for_date, hour, parameter)


router.include_router(daily_router)
router.include_router(hourly_router, dependencies=[Depends(_validate_hourly_run_type)])
