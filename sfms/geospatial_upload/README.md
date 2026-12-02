# SFMS API integration for the geospatial team

## Background

The geospatial team uses its own SFMS system to produce rasters, then runs ArcPy
scripts to project them to BC Albers, reclassify them into polygons, load an SDE
geodatabase and export shapefiles for distribution.

## Our changes

The `_API.py` scripts here adapt original scripts to download rasters from the WPS API
instead of reading outputs from the team's SFMS system. `sfms_api.py` provides
the shared layer definitions, configuration reader and downloads. The config
sample, tests and operator instructions support this integration.

The API supplies daily actuals calculated by modernized SFMS. Currently only
temperature, relative humidity, precipitation, wind direction and wind speed are
enabled. Other layers are commented out in `DAILY_LAYERS`. Disabled layers' SDE
targets and shapefiles are left alone.

## Preserve the existing process

The goal for now is to change how the team gets its data while maintaining its
GIS process as much as possible.

Missing rasters still leave enabled outputs cleared, matching the original
process. An API 404 means a raster is missing.
The scripts also retain the original date and hour defaults and batch job usage.

Local tests use fake HTTP responses and ArcPy substitutes under Python 3. They do
not verify real ArcPy execution.

See [INSTRUCTIONS.md](INSTRUCTIONS.md) for setup and running the API scripts.
