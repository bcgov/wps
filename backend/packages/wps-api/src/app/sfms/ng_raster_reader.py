"""raster key resolution and point sampling for the SFMS NG API."""

import logging
import math
from datetime import date as Date
from datetime import datetime, time, timezone
from typing import Literal

from botocore.exceptions import ClientError
from fastapi import HTTPException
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
from wps_shared.utils.s3_client import S3Client

from app.sfms.ng_schema import (
    DailyFBPParameter,
    DailyFWIParameter,
    DailyParameter,
    DailyWeatherParameter,
    HourlyFWIParameter,
    HourlyParameter,
)

logger = logging.getLogger(__name__)
_addresser = SFMSNGRasterAddresser()


class _ManifestInputs(BaseModel):
    static_rasters: dict[str, str] = Field(default_factory=dict)


class _RunManifest(BaseModel):
    # only parse the fields needed for reading, without constructing the pipeline's writer
    version: Literal[1]
    status: Literal["running", "success", "failed"]
    for_date: Date
    run_type: RunType
    input: _ManifestInputs = Field(default_factory=_ManifestInputs)


def _object_store_error(error: ClientError) -> HTTPException:
    code = error.response["Error"]["Code"]
    status = 404 if code in ("NoSuchKey", "404", "NotFound") else 502
    return HTTPException(status_code=status, detail=f"Object store error: {code}")


async def _read_object(s3_client: S3Client, key: str) -> bytes:
    try:
        return await s3_client.read_object(key)
    except ClientError as error:
        raise _object_store_error(error) from error


async def sample_raster_value(
    s3_client: S3Client, key: str, lat: float, lon: float
) -> float | None:
    logger.info("Sampling raster at (%s, %s) from %s", lat, lon, key)
    raster_bytes = await _read_object(s3_client, key)
    try:
        with WPSDataset.from_bytes(raster_bytes) as dataset:
            value = dataset.extract_value_at_point(lat, lon)
    except RuntimeError as error:
        # GDAL raises RuntimeError for a raster it can't open or read
        logger.error("Unreadable raster: %s", key, exc_info=True)
        raise HTTPException(status_code=502, detail="Unreadable raster") from error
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
                status_code=502,
                detail="SFMS NG run manifest does not match its key",
            )
        if manifest.status != "success":
            continue
        grass_curing = manifest.input.static_rasters.get("grass_curing")
        if grass_curing:
            return grass_curing
        break

    raise HTTPException(status_code=404, detail="Archived grass curing input not found")


async def daily_raster_key(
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


async def daily_sample_value(
    s3_client: S3Client,
    for_date: Date,
    parameter: DailyParameter,
    run_type: RunType,
    lat: float,
    lon: float,
) -> float | None:
    key = await daily_raster_key(s3_client, for_date, parameter, run_type)
    return await sample_raster_value(s3_client, key, lat, lon)


def hourly_raster_key(for_date: Date, hour: int, parameter: HourlyParameter) -> str:
    target = datetime.combine(for_date, time(hour=hour), tzinfo=timezone.utc)
    if isinstance(parameter, HourlyFWIParameter):
        return _addresser.get_index_key(
            target, FWIParameter(parameter.value), RunType.ACTUAL, HOURLY_CADENCE
        )
    return _addresser.get_weather_key(target, parameter, RunType.ACTUAL, HOURLY_CADENCE)
