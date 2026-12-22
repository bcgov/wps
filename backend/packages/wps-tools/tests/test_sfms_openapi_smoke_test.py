from datetime import date

import pytest
import requests
import responses

from wps_tools.sfms_openapi_smoke_test import FAMILIES, main, run_smoke_test

BASE = "https://sfms.example"
DAY = date(2026, 7, 1)
RATE = 1000
VALID = {"latitude": 50.7, "cfb": 0.5, "wind_speed": 10.0, "unavailable": []}


def nullable_number(**bounds):
    return {"anyOf": [{"type": "number", **bounds}, {"type": "null"}]}


def build_spec():
    schema = {
        "type": "object",
        "required": list(VALID),
        "properties": {
            "latitude": {"type": "number"},
            "cfb": nullable_number(minimum=0, maximum=1),
            "wind_speed": nullable_number(),
            "unavailable": {"type": "array", "items": {"enum": ["cfb", "wind_speed"]}},
        },
    }
    content = {"application/json": {"schema": {"$ref": "#/components/schemas/Values"}}}
    for_date = {"name": "for_date", "in": "path", "required": True, "schema": {"type": "string"}}
    operation = {
        "get": {
            "parameters": [for_date],
            "responses": {
                "200": {"description": "Values", "content": content},
                "404": {"description": "No data"},
            },
        }
    }
    return {
        "openapi": "3.1.0",
        "info": {"title": "SFMS", "version": "1"},
        "paths": {f"/sfms/v1/daily/{name}/{{for_date}}/values": operation for name in FAMILIES},
        "components": {"schemas": {"Values": schema}},
    }


@pytest.fixture
def api(monkeypatch):
    monkeypatch.setenv("SFMS_API_KEY", "key")
    with responses.RequestsMock(assert_all_requests_are_fired=False) as mock:
        mock.get(f"{BASE}/api/openapi.json", json=build_spec())
        yield mock


def values_url(family):
    return f"{BASE}/api/sfms/v1/daily/{family}/{DAY}/values"


def run(api, **fbp_reply):
    """Run one date with valid FWI and weather responses, and the given FBP response."""
    api.get(values_url("fwi"), json=VALID)
    api.get(values_url("weather"), json=VALID)
    api.get(values_url("fbp"), **fbp_reply)
    return run_smoke_test(BASE, DAY, DAY, every=1, rate=RATE)


@pytest.mark.parametrize(
    "reply, expected",
    [
        ({"json": VALID}, f'PASS    {DAY} fbp at 50.7, -120.3: {{"latitude": 50.7, "cfb": 0.5'),
        ({"json": {**VALID, "cfb": None, "unavailable": ["cfb"]}}, '"cfb": null'),
        ({"json": {"detail": "not found"}, "status": 404}, f"NO DATA {DAY} fbp"),
    ],
)
def test_valid_responses_pass(api, capsys, reply, expected):
    assert run(api, **reply)
    assert expected in capsys.readouterr().out


@pytest.mark.parametrize(
    "reply, reason",
    [
        ({"json": {**VALID, "cfb": 2.0}}, "$.cfb: 2.0 is not valid"),
        ({"json": {**VALID, "unavailable": ["ros"]}}, "$.unavailable[0]: 'ros' is not one of"),
        ({"json": {"latitude": 50.7, "cfb": 0.5, "unavailable": []}}, "'wind_speed' is a required"),
        ({"body": "<html>", "content_type": "text/html"}, "text/html"),
        ({"body": "{", "content_type": "application/json"}, "application/json"),
        ({"json": {"detail": "boom"}, "status": 500}, "500"),
        ({"status": 302, "headers": {"Location": "https://elsewhere.example"}}, "302"),
        ({"body": requests.ConnectionError("unreachable")}, "unreachable"),
    ],
)
def test_bad_responses_fail(api, capsys, reply, reason):
    assert not run(api, **reply)
    failed = [line for line in capsys.readouterr().out.splitlines() if line.startswith("FAIL")]
    assert failed[0].startswith(f"FAIL    {DAY} fbp at 50.7, -120.3: ")
    assert reason in failed[0]


def test_no_data_at_all_fails(api):
    for family in FAMILIES:
        api.get(values_url(family), status=404)

    assert not run_smoke_test(BASE, DAY, DAY, every=1, rate=RATE)


def test_no_rate_limit(api):
    for family in FAMILIES:
        api.get(values_url(family), json=VALID)

    assert run_smoke_test(BASE, DAY, DAY, every=1, rate=0)


def test_rate_limited_request_is_retried(api):
    api.get(values_url("fbp"), status=429, headers={"Retry-After": "0"})

    assert run(api, json=VALID)


def test_rejected_key_stops_the_run(api):
    api.get(values_url("fwi"), status=401)

    with pytest.raises(SystemExit):
        run_smoke_test(BASE, DAY, DAY, every=1, rate=RATE)
    assert api.calls[-1].request.headers["X-API-Key"] == "key"


def test_missing_key_is_reported_before_any_request(api, monkeypatch, capsys):
    monkeypatch.delenv("SFMS_API_KEY")
    arguments = ["smoke", "--base", BASE, "--start", "2026-07-01", "--end", "2026-07-01"]
    monkeypatch.setattr("sys.argv", arguments)

    with pytest.raises(SystemExit):
        main()
    assert "set SFMS_API_KEY" in capsys.readouterr().err
    assert len(api.calls) == 0
