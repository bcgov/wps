"""Check the SFMS v1 daily /values responses against the API's own OpenAPI spec, over a date range.

Usage:
    export SFMS_API_KEY=...
    python -m wps_tools.sfms_openapi_smoke_test \
        --base https://psu.api.gov.bc.ca --start 2026-04-01 --end 2026-10-31

    # local API: no key or rate limit
    python -m wps_tools.sfms_openapi_smoke_test \
        --base http://localhost:8082 --start 2026-04-01 --end 2026-10-31 --rate 0

Dates without data (404) are counted, but only fail the test when no date has any.
"""

import argparse
import os
import sys
from collections import Counter
from datetime import date, timedelta

import requests
from openapi_core import OpenAPI
from openapi_core.contrib.requests import RequestsOpenAPIRequest, RequestsOpenAPIResponse
from openapi_core.exceptions import OpenAPIError
from requests_ratelimiter import LimiterAdapter
from urllib3 import Retry

FAMILIES = ("fwi", "fbp", "weather")
# each date samples the next point: Kamloops, Prince George, Fort Nelson, Cranbrook, Smithers
POINTS = ((50.7, -120.3), (53.9, -122.7), (58.8, -122.7), (49.5, -115.8), (54.8, -127.2))


def build_session(base: str, rate: float) -> requests.Session:
    session = requests.Session()
    if rate:
        retry = Retry(total=3, backoff_factor=1, status_forcelist=[429], raise_on_status=False)
        session.mount(base, LimiterAdapter(per_minute=rate, max_retries=retry))
    # a deployed API is https, and a local one needs no key
    if base.startswith("https://"):
        session.headers["X-API-Key"] = os.environ.get("SFMS_API_KEY", "")
    return session


def load_openapi(session: requests.Session, base: str) -> OpenAPI:
    response = session.get(f"{base}/api/openapi.json", timeout=30)
    response.raise_for_status()
    # the spec doesn't name a server, which openapi-core needs to match a URL to its path
    return OpenAPI.from_dict({**response.json(), "servers": [{"url": f"{base}/api"}]})


def find_problem(openapi: OpenAPI, response: requests.Response) -> str | None:
    """Why a response fails the test, or None when it's valid."""
    if response.status_code not in (200, 404):
        return f"{response.status_code} {response.text}"
    try:
        openapi.validate_response(
            RequestsOpenAPIRequest(response.request), RequestsOpenAPIResponse(response)
        )
    except OpenAPIError as error:
        schema_errors = getattr(error.__cause__, "schema_errors", None)
        if not schema_errors:
            return str(error.__cause__ or error)
        reasons = [f"{reason.json_path}: {reason.message}" for reason in schema_errors]
        return f"{'; '.join(reasons)} in {response.text}"
    return None


def run_smoke_test(base: str, start: date, end: date, every: int, rate: float) -> bool:
    """Request every family for each date, returning whether every response was valid."""
    session = build_session(base, rate)
    openapi = load_openapi(session, base)
    results = Counter()

    for index, offset in enumerate(range(0, (end - start).days + 1, every)):
        for_date = start + timedelta(days=offset)
        lat, lon = POINTS[index % len(POINTS)]
        for family in FAMILIES:
            try:
                response = session.get(
                    f"{base}/api/sfms/v1/daily/{family}/{for_date}/values",
                    params={"lat": lat, "lon": lon},
                    timeout=90,
                    # requests would forward the API key to wherever a redirect points
                    allow_redirects=False,
                )
            except requests.RequestException as error:
                result, detail = "FAIL", str(error)
            else:
                if response.status_code in (401, 403):
                    sys.exit(f"{base} rejected SFMS_API_KEY ({response.status_code})")
                problem = find_problem(openapi, response)
                if problem:
                    result, detail = "FAIL", problem
                else:
                    result = "PASS" if response.status_code == 200 else "NO DATA"
                    detail = response.text
            results[result] += 1
            print(f"{result:<7} {for_date} {family} at {lat}, {lon}: {detail}", flush=True)

    print(", ".join(f"{result}: {count}" for result, count in results.items()))
    return not results["FAIL"] and results["PASS"] > 0


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--base", required=True, help="API address, without /api")
    parser.add_argument("--start", type=date.fromisoformat, required=True, help="YYYY-MM-DD")
    parser.add_argument("--end", type=date.fromisoformat, required=True, help="YYYY-MM-DD")
    parser.add_argument("--every", type=int, default=1, help="only test every Nth date")
    parser.add_argument("--rate", type=float, default=55, help="requests a minute, 0 for no limit")
    args = parser.parse_args()
    if args.base.startswith("https://") and not os.environ.get("SFMS_API_KEY"):
        parser.error("set SFMS_API_KEY to an API key for this gateway")

    passed = run_smoke_test(args.base.rstrip("/"), args.start, args.end, args.every, args.rate)
    print("PASSED" if passed else "FAILED")
    sys.exit(0 if passed else 1)


if __name__ == "__main__":
    main()
