"""
The rasters SFMS runs produce, by kind, and the S3 keys they're stored at. Defined apart from the
raster graph so the run context and manifest can name them too.
"""

import enum
from collections.abc import Mapping

from wps_shared.sfms.raster_addresser import (
    FBPParameter,
    FWIParameter,
    GDALPath,
    S3Key,
    SFMSInterpolatedWeatherParameter,
)


class DerivedRaster(enum.Enum):
    """Derived rasters that aren't weather, FWI or FBP parameters, such as FMC and danger rating."""

    FMC = "fmc"
    TEMPORAL_FUEL = "temporal_fuel"
    DANGER_RATING = "danger_rating"


Raster = SFMSInterpolatedWeatherParameter | FWIParameter | FBPParameter | DerivedRaster

RasterKeys = Mapping[Raster, S3Key]
"""S3 key of each of a step's rasters."""

RasterPaths = Mapping[Raster, GDALPath]
"""GDAL path of each raster a node reads."""

WeatherKeys = Mapping[SFMSInterpolatedWeatherParameter, S3Key]
"""The object store keys of the weather rasters a run interpolated, by parameter."""

FWIKeys = Mapping[FWIParameter, S3Key]
"""The object store keys of FWI index rasters, by parameter."""
