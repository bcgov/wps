"""Serves legacy SFMS and SFMS NG raster endpoints through the APS Kong gateway."""

import logging
from textwrap import dedent

import sentry_sdk
from fastapi import Depends, FastAPI, Request, Response
from fastapi.security import APIKeyHeader
from starlette.applications import Starlette
from starlette.middleware.base import BaseHTTPMiddleware
from wps_shared import config
from wps_shared.chatops_notification import send_chatops_notification
from wps_shared.utils.s3_client import s3_client_lifespan
from wps_shared.wps_logging import configure_logging

from app.routers import sfms_fwi, sfms_ng

configure_logging()

logger = logging.getLogger(__name__)

API_INFO = dedent("""
    Description: SFMS raster downloads and point sampling.

    Versioned daily endpoints provide actuals and forecasts from the modernized SFMS
    for FWI, FBP, and weather inputs. Versioned hourly endpoints provide actual weather,
    FFMC, ISI, and FWI. Existing unversioned daily FWI and hourly FFMC endpoints use legacy SFMS.

    Request access to SFMS API through the [API Services Portal](https://api.gov.bc.ca).
    Once approved, send your API key in the `X-API-Key` header on data requests.
    In Swagger UI, select Authorize and enter your key. Documentation is publicly accessible.

    Daily GET endpoints for the modernized SFMS use URL query parameters.
    Point sampling requires `lat` and `lon`. The optional `run_type` query parameter
    accepts `actual` or `forecast` and defaults to `actual`.

    Hourly endpoints use `/api/sfms/v1/hourly/{fwi,weather}/{for_date}/{hour}`.
    Supply `for_date` as an ISO 8601 date (`YYYY-MM-DD`) and `hour` as an integer from `0` to
    `23`, both in UTC. Rasters are selected by whole hour, so minutes and seconds are not accepted.
    Only `run_type=actual` is supported. For `/2026-10-13/20`, point responses return
    `"datetime": "2026-10-13T20:00:00Z"`, where minutes and seconds are always zero.
    Append one of these to the path:

    - `/{parameter}` to download a raster
    - `/{parameter}/value` to sample one value
    - `/values` to sample a family

    Rasters may be overwritten by later runs and do not form atomic snapshots.
    Hourly weather may arrive before FWI, which requires daily BUI.
    Daily FMC is shared across run types. Daily grass
    curing uses the latest successful run's archived input and is unavailable if none was recorded.

    Example request:

    ```http
    GET /api/sfms/v1/daily/fwi/2026-10-13/ffmc/value?lat=49.0&lon=-123.0&run_type=forecast
    X-API-Key: YOUR_API_KEY
    ```

    Warranty Disclaimer:

    This PSU API and related documentation is provided as a public service by the
    Government of British Columbia, Box 9411, Victoria, British
    Columbia, Canada V8W 9V1.

    This PSU API and related documentation are provided \"as is\" without
    warranty of any kind, whether express or implied. Users of this
    software and documentation do so at their own risk. All implied
    warranties, including, without limitation, implied warranties of
    merchantability, fitness for a particular purpose, and
    non - infringement, are hereby expressly disclaimed. Links and
    references to any other websites or software are provided for
    information only and listing shall not be taken as endorsement of
    any kind.

    The Government of British Columbia is not responsible for the
    content or reliability of any linked software and websites and does
    not endorse the content, products, services or views expressed
    within them. It is the responsibility of all persons who use the PSU API
    and documentation to independently confirm the accuracy of the
    data, information, or results obtained through their use.

    Limitation of Liabilities Under no circumstances will the Government
    of British Columbia be liable to any person or business entity for
    any direct, indirect, special, incidental, consequential, or other
    damages based on any use of this software and documentation or any
    other software to which this site is linked, including, without
    limitation, any lost profits, business interruption, or loss of
    programs or information, even if the Government of British Columbia
    has been specifically advised of the possibility of such damages.""")

if config.get("ENVIRONMENT") == "production":
    sentry_sdk.init(
        dsn=config.get("SENTRY_DSN"),
        environment=config.get("ENVIRONMENT"),
        traces_sample_rate=0.5,
        profiles_sample_rate=0.5,
    )

api = FastAPI(
    title="SFMS Raster API",
    description=API_INFO,
    version="1.0.0",
    license_info={
        "name": "Access Only",
        "url": "https://www2.gov.bc.ca/gov/content/home/copyright",
    },
)
app = Starlette(lifespan=s3_client_lifespan)
app.mount("/api", app=api)


async def catch_exception_middleware(request: Request, call_next):
    """Basic middleware to catch all unhandled exceptions and log them to the terminal."""
    try:
        return await call_next(request)
    except Exception as exc:
        logger.exception("%s %s", request.method, request.url.path)
        rc_message = f"Exception occurred {request.method} {request.url.path}"
        send_chatops_notification(rc_message, exc)
        raise


app.add_middleware(BaseHTTPMiddleware, dispatch=catch_exception_middleware)
api.middleware("http")(catch_exception_middleware)

# the gateway strips credentials before forwarding requests, so missing keys must be accepted
gateway_api_key = APIKeyHeader(
    name="X-API-Key",
    scheme_name="ApiKeyAuth",
    description="API key issued through the API Services Portal at https://api.gov.bc.ca.",
    auto_error=False,
)
GATEWAY_RESPONSES = {
    401: {"description": "Gateway authentication failed: API key is missing or invalid"},
    429: {"description": "Gateway rate limit exceeded: 60 requests per minute per consumer"},
}

api.include_router(
    sfms_fwi.router,
    dependencies=[Depends(gateway_api_key)],
    responses=GATEWAY_RESPONSES,
)
api.include_router(
    sfms_ng.router,
    prefix="/sfms/v1",
    dependencies=[Depends(gateway_api_key)],
    responses=GATEWAY_RESPONSES,
)


@api.get("/ready", include_in_schema=False)
async def get_ready():
    """A simple endpoint for OpenShift readiness."""
    return Response()


@api.get("/health", include_in_schema=False)
async def get_health():
    """A simple endpoint for OpenShift healthchecks.

    Request handling only reads from the object store, with no per-request
    database dependency, so being up is being healthy. (Postgres is still
    configured for this service's startup migrations.)"""
    return {"healthy": True, "message": "ok"}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=8080)
