# Regenerate SFMS Daily Actuals

Use `app.jobs.sfms_daily_backfill` to regenerate SFMS daily actuals for an inclusive date range. For a single actuals date, set `START_DATE` and `END_DATE` to the same date.

Historical forecasts cannot be regenerated from WF1 because WF1 forecast records are overwritten by actuals. If today's forecast job needs to be rerun, use the deployed CronJob directly.

## OpenShift Backfill Job

Generate a one-off Job from the actuals CronJob so it inherits the same image, database, WF1, Redis, object-store, and ChatOps configuration:

```bash
PROJ_TARGET=e1e498-prod
START_DATE=2026-06-25
END_DATE=2026-06-27
JOB_NAME=sfms-daily-backfill-${START_DATE//-/}-to-${END_DATE//-/}

PROJ_TARGET=${PROJ_TARGET} \
START_DATE=${START_DATE} \
END_DATE=${END_DATE} \
JOB_NAME=${JOB_NAME} \
bash openshift/scripts/oc_generate_sfms_daily_backfill_job.sh prod \
  > /tmp/${JOB_NAME}.yaml
```

Set `CONTINUE_ON_ERROR=true` when generating the YAML if you want the pod to attempt later dates after a date fails. The Job will still fail at the end if any date failed.

Run and watch it:

```bash
oc -n ${PROJ_TARGET} apply -f /tmp/${JOB_NAME}.yaml
oc -n ${PROJ_TARGET} logs -f job/${JOB_NAME}
```

Backfills overwrite the same SFMS raster keys for each target date and create new `sfms_run` / `sfms_run_log` rows for auditability. Each run also writes an input/output manifest under `sfms_ng/runs/`, in its target date's folder and named by its run datetime, so the exact rasters a run used survive those overwrites — see [SFMS_RUN_TRACING.md](SFMS_RUN_TRACING.md).

For FWI regeneration, the first date in the range needs the previous day's actual FFMC/DMC/DC rasters to exist unless the first date is one of the April/May Monday re-interpolation days. If those seed rasters are missing, the actual weather rasters are still regenerated but FWI calculation is skipped.

## Smoke Test the API

After a backfill or a pipeline change, use `wps_tools.sfms_openapi_smoke_test` to check that the SFMS API can serve the rasters. For each date, it requests the daily FWI, FBP and weather `/values` endpoints at one point in BC, and checks each response against the OpenAPI spec the API serves.

Run it from `backend`. Replace `<api-key>` with a key for the gateway you're testing, and `<pr-number>` with your PR's number. Test and production keys aren't interchangeable:

```bash
export SFMS_API_KEY='<api-key>'
uv run --project packages/wps-tools python -m wps_tools.sfms_openapi_smoke_test \
  --base 'https://psu-pr-<pr-number>-api-gov-bc-ca.test.api.gov.bc.ca' \
  --start 2026-04-01 \
  --end 2026-10-31 | tee /tmp/sfms-smoke-test.txt
```

It prints a line for each request with its result, inputs and response, and `tee` also saves them to a file. To list only the problems:

```bash
grep -E '^(FAIL|NO DATA)' /tmp/sfms-smoke-test.txt
```

For production, use `--base https://psu.api.gov.bc.ca`. Add `--every 14` for a quicker pass over every 14th date. To test a local API, use `--base http://localhost:8082 --rate 0`, which needs no key.

Dates without data (404) are counted, but only fail the test when no date has any. Missing rasters and null values pass, because the spec allows them. It samples one point per family per date, so a pass doesn't check every pixel, and it doesn't cover the hourly endpoints.
