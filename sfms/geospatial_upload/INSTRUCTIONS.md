# Run the SFMS API scripts

## Setup

1. Use your existing Esri Python 2.7 installation with ArcPy
2. Keep `sfms_api.py`, `copy_sfms_tifs_to_fgdb_api.py` and
   `create_daily_feature_classes_and_load_sde_api.py` together in one folder.
3. Copy `config.ini.example` to `config.ini` in that folder and enter your API key
   and existing SDE connection path and feature class prefix:

   ```ini
   [sfms]
   api_url = https://psu.api.gov.bc.ca
   api_key = your_api_key_here
   sde_feature_class_prefix = C:\path\to\connection.sde\schema.SFMS_
   ```

   Replace the example SDE path and schema with your existing values. Keep the
   feature class prefix, such as `SFMS_`, at the end. Use no quotes or doubled
   backslashes. Keep this file private.

4. Check the local folder paths near the top of both API scripts.
   Your existing Albers `.prj` file, reclassification GDB and SDE layers are required.

## Run

In an existing Windows batch job, replace the script names:

- `CopySFMSTIFstofGDB.py` becomes `copy_sfms_tifs_to_fgdb_api.py`.
- `Create_DailyFeatureClassesAndLoadSDE.py` becomes
  `create_daily_feature_classes_and_load_sde_api.py`.

Keep the existing Python path, date arguments if present, error checks and log
redirection. Run the second script only if the first succeeds.

If no date or hour is supplied, the scripts use the server's current date and hour,
matching the original process. For reruns, pass the same `YYYYMMDD` date and two
digit hour to both scripts. The hour labels the output; it does not request hourly
weather.

The first script downloads and projects the rasters. The second creates polygons,
updates SDE and exports shapefiles. Use both API scripts together, not the original
scripts.

Missing rasters reported as HTTP 404 are skipped. Their enabled SDE targets are
cleared and old shapefiles removed, matching the original process. Other download
errors stop the job.
