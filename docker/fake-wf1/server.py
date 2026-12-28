"""Fake WF1 (WFWX fire weather API) for the local Compose stack.

Serves just enough of WF1 for the app to start without credentials:
- the OAuth token endpoint
- stations: the station records in the test fixtures, filtered by status or code and paged like WF1
- station groups, dailies and hourlies: empty pages (no weather data yet)
- forecast submission (daily-bulk): accepted and discarded

Standard library only. Opt-in via `--profile fake-wf1`; set all four WFWX_* vars in `.env` or
your shell to point `api` at it (see README.md).
"""

import json
import logging
import math
import os
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

logging.basicConfig(level=logging.INFO, format="fake-wf1 %(levelname)s %(message)s")
logger = logging.getLogger("fake-wf1")

FIXTURES = os.environ.get("FAKE_WF1_FIXTURES", "/fixtures")
PORT = int(os.environ.get("FAKE_WF1_PORT", "8081"))
STATION_PAGES = [
    "stations__size_1000_sort_displayLabel_page_0_query_stationStatus.id_is_active.json",
    "stations__size_1000_sort_displayLabel_page_1_query_stationStatus.id_is_active.json",
]

TOKEN = {"access_token": "fake-wf1-token", "token_type": "bearer", "expires_in": 43199}


def load_stations() -> list:
    stations = []
    for name in STATION_PAGES:
        with open(os.path.join(FIXTURES, name), encoding="utf-8") as fixture:
            stations.extend(json.load(fixture)["_embedded"]["stations"])
    return stations


STATIONS = load_stations()


def page(items: list, key: str, query: dict) -> dict:
    """One page of `items` in WF1's HAL shape, using the request's size and page."""
    size = max(int(query.get("size", ["1000"])[0]), 1)
    number = max(int(query.get("page", ["0"])[0]), 0)
    return {
        "_embedded": {key: items[number * size : (number + 1) * size]},
        "page": {
            "size": size,
            "totalElements": len(items),
            "totalPages": max(math.ceil(len(items) / size), 1),
            "number": number,
        },
    }


def filter_stations(rsql: str) -> list:
    """Supports the API's two filters: stationStatus.id=="X",... and stationCode==N or ..."""
    statuses = set(re.findall(r'stationStatus\.id=="(\w+)"', rsql))
    codes = {int(code) for code in re.findall(r"stationCode==(\d+)", rsql)}
    result = STATIONS
    if statuses:
        result = [s for s in result if s["stationStatus"]["id"] in statuses]
    if codes:
        result = [s for s in result if s["stationCode"] in codes]
    return result


class Handler(BaseHTTPRequestHandler):
    def _send(self, status: int, body: dict | list) -> None:
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        url = urlsplit(self.path)
        path = url.path
        query = parse_qs(url.query)
        rsql = query.get("query", [""])[0]
        try:
            self._route(path, query, rsql)
        except ValueError:  # e.g. a non-numeric size or page
            self._send(400, {"detail": "size and page must be integers"})

    def _route(self, path: str, query: dict, rsql: str) -> None:
        if path.endswith("/oauth/token"):
            self._send(200, TOKEN)
        elif path.endswith(("/v1/stations", "/v1/stations/rsql")):
            self._send(200, page(filter_stations(rsql), "stations", query))
        elif path.endswith("/v1/stationGroups"):
            self._send(200, page([], "stationGroups", query))
        elif re.search(r"/v1/stationGroups/[^/]+/members$", path):
            self._send(200, [])
        elif "/v1/dailies/" in path:
            self._send(200, page([], "dailies", query))
        elif "/v1/hourlies/" in path:
            self._send(200, page([], "hourlies", query))
        else:
            self._send(404, {"detail": "fake WF1 does not serve this path"})

    def do_POST(self) -> None:
        path = urlsplit(self.path).path
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self._send(400, {"detail": "Content-Length must be a non-negative integer"})
            return
        if length < 0:
            self._send(400, {"detail": "Content-Length must be a non-negative integer"})
            return
        self.rfile.read(length)
        if path.endswith("/v1/dailies/daily-bulk"):
            logger.info("forecast submission accepted and discarded (fake WF1)")
            self._send(201, {})
        else:
            self._send(404, {"detail": "fake WF1 does not serve this path"})

    def log_message(self, format, *args) -> None:
        logger.info("%s %s", self.address_string(), format % args)


if __name__ == "__main__":
    logger.info("loaded %d fixture stations; serving on :%d", len(STATIONS), PORT)
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
