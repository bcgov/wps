"""exercise SFMS NG routing with real raster samples and a fake object store."""

import json
from unittest.mock import AsyncMock, call

import numpy as np
import pytest
from app import sfms_main
from botocore.exceptions import ClientError
from fastapi.testclient import TestClient
from osgeo import gdal
from wps_shared.tests.geospatial.dataset_common import create_test_dataset
from wps_shared.utils.s3_client import S3Client, get_s3_client

BASE_URL = "/api/sfms/v1/daily"
FOR_DATE = "2026-10-13"
COORDINATES = {"lat": 49.5, "lon": -123.5}
FAMILIES = {
    "fwi": ("ffmc", "dmc", "dc", "isi", "bui", "fwi", "danger_rating"),
    "fbp": ("sfc", "ros", "hfi", "tfc", "cfb", "fire_area_30min", "fmc", "ignition_probability"),
    "weather": (
        "temperature",
        "relative_humidity",
        "wind_speed",
        "wind_direction",
        "precipitation",
        "grass_curing",
    ),
}
PARAMETERS = [
    (family, parameter) for family, parameters in FAMILIES.items() for parameter in parameters
]
RUN_TYPES = (None, "forecast")


def manifest_key(run_type="actual", hour="00"):
    return (
        f"sfms_ng/runs/{run_type}/2026/10/13/"
        f"target-{FOR_DATE}_run-2026-10-14T{hour}-00-00.000000Z.json"
    )


def archive_key(run_type="actual"):
    return f"sfms_ng/static/archive/percent_grass_curing/{run_type}-hash.tif"


def manifest_bytes(run_type="actual", status="success", grass_curing="recorded"):
    static_rasters = {}
    if grass_curing == "recorded":
        static_rasters["grass_curing"] = archive_key(run_type)
    return json.dumps(
        {
            "version": 1,
            "for_date": FOR_DATE,
            "run_type": run_type,
            "status": status,
            "input": {"static_rasters": static_rasters},
        }
    ).encode()


def expected_key(parameter, run_type="actual"):
    if parameter == "fmc":
        return "sfms_ng/static/fmc/2026/10/13/fmc_20261013.tif"
    if parameter == "grass_curing":
        return archive_key(run_type)
    return f"sfms_ng/{run_type}/2026/10/13/{parameter}_20261013.tif"


def s3_error(code):
    return ClientError({"Error": {"Code": code}}, "GetObject")


@pytest.fixture
def make_raster_bytes(tmp_path):
    def make(value):
        dataset = create_test_dataset(
            "sample", 2, 2, (-124, -122, 48, 50), 4326, no_data_value=-9999
        )
        dataset.GetRasterBand(1).WriteArray(np.array([[value, -9999], [np.nan, np.inf]]))
        path = tmp_path / f"sample-{value}.tif"
        output = gdal.GetDriverByName("GTiff").CreateCopy(str(path), dataset)
        output.Close()
        dataset.Close()
        return path.read_bytes()

    return make


@pytest.fixture
def raster_bytes(make_raster_bytes):
    return make_raster_bytes(42)


@pytest.fixture
def storage(raster_bytes):
    objects = {}
    for run_type in ("actual", "forecast"):
        objects[manifest_key(run_type)] = manifest_bytes(run_type)
        for _, parameter in PARAMETERS:
            objects[expected_key(parameter, run_type)] = raster_bytes

    def read(key):
        if key not in objects:
            raise s3_error("NoSuchKey")
        return objects[key]

    async def stream(key, byte_range):
        body = read(key)
        headers = {"ContentType": "image/tiff", "ContentLength": len(body), "ETag": '"test"'}
        if byte_range:
            assert byte_range == "bytes=0-3"
            headers["ContentRange"] = f"bytes 0-3/{len(body)}"
            body = body[:4]

        async def chunks():
            yield body

        return chunks(), headers

    async def list_objects(**kwargs):
        return {
            "Contents": [
                {"Key": key} for key in sorted(objects) if key.startswith(kwargs["Prefix"])
            ]
        }

    s3_client = S3Client(server="test", user_id="test", secret_key="test", bucket="test")
    s3_client.read_object = AsyncMock(side_effect=read)
    s3_client.stream = AsyncMock(side_effect=stream)
    s3_client.client = AsyncMock()
    s3_client.client.list_objects_v2.side_effect = list_objects
    return s3_client, objects


@pytest.fixture
def client(storage):
    s3_client, _ = storage
    overrides = sfms_main.api.dependency_overrides
    overrides[get_s3_client] = lambda: s3_client
    yield TestClient(sfms_main.app)
    overrides.pop(get_s3_client, None)


@pytest.mark.parametrize("family,parameter", PARAMETERS)
@pytest.mark.parametrize("run_type", RUN_TYPES)
def test_downloads_each_parameter(client, storage, raster_bytes, family, parameter, run_type):
    params = {} if run_type is None else {"run_type": run_type}
    response = client.get(f"{BASE_URL}/{family}/{FOR_DATE}/{parameter}", params=params)

    assert response.status_code == 200
    assert response.content == raster_bytes
    assert response.headers["content-type"] == "image/tiff"
    storage[0].stream.assert_awaited_once_with(expected_key(parameter, run_type or "actual"), None)


@pytest.mark.parametrize(
    "family,parameter", [("fwi", "ffmc"), ("fbp", "hfi"), ("weather", "temperature")]
)
@pytest.mark.parametrize("run_type", RUN_TYPES)
def test_samples_value_from_each_family(client, storage, family, parameter, run_type):
    params = {**COORDINATES}
    if run_type:
        params["run_type"] = run_type
    response = client.get(f"{BASE_URL}/{family}/{FOR_DATE}/{parameter}/value", params=params)

    assert response.status_code == 200
    assert response.json() == {
        "date": FOR_DATE,
        "run_type": run_type or "actual",
        "parameter": parameter,
        "latitude": COORDINATES["lat"],
        "longitude": COORDINATES["lon"],
        "value": 42.0,
    }
    assert storage[0].read_object.await_args == call(expected_key(parameter, run_type or "actual"))


@pytest.mark.parametrize("family", FAMILIES)
@pytest.mark.parametrize("run_type", RUN_TYPES)
def test_samples_family(client, storage, make_raster_bytes, family, run_type):
    values = {parameter: float(index) for index, parameter in enumerate(FAMILIES[family], start=1)}
    for parameter, value in values.items():
        storage[1][expected_key(parameter, run_type or "actual")] = make_raster_bytes(value)

    params = {**COORDINATES}
    if run_type:
        params["run_type"] = run_type
    response = client.get(f"{BASE_URL}/{family}/{FOR_DATE}/values", params=params)

    assert response.status_code == 200
    assert response.json() == {
        "date": FOR_DATE,
        "run_type": run_type or "actual",
        "latitude": COORDINATES["lat"],
        "longitude": COORDINATES["lon"],
        **values,
        "unavailable": [],
    }
    storage[0].read_object.assert_has_awaits(
        [call(expected_key(parameter, run_type or "actual")) for parameter in FAMILIES[family]],
        any_order=True,
    )


@pytest.mark.parametrize(
    "family,parameter", [("fwi", "fwi"), ("fbp", "fmc"), ("weather", "grass_curing")]
)
def test_range_download(client, storage, raster_bytes, family, parameter):
    response = client.get(
        f"{BASE_URL}/{family}/{FOR_DATE}/{parameter}", headers={"Range": "bytes=0-3"}
    )
    assert response.status_code == 206
    assert response.content == raster_bytes[:4]
    assert response.headers["content-range"] == f"bytes 0-3/{len(raster_bytes)}"
    assert response.headers["content-length"] == "4"
    assert response.headers["content-disposition"].endswith(
        expected_key(parameter).rsplit("/", 1)[1]
    )
    storage[0].stream.assert_awaited_once_with(expected_key(parameter), "bytes=0-3")


@pytest.mark.parametrize("path", ["ffmc/value", "values"])
@pytest.mark.parametrize("lat,lon", [(0, 0), (49.5, -122.5), (48.5, -123.5), (48.5, -122.5)])
def test_samples_null_outside_extent_on_nodata_or_nonfinite(client, path, lat, lon):
    response = client.get(f"{BASE_URL}/fwi/{FOR_DATE}/{path}", params={"lat": lat, "lon": lon})
    assert response.status_code == 200
    data = response.json()
    if path == "values":
        assert all(data[parameter] is None for parameter in FAMILIES["fwi"])
        assert data["unavailable"] == []
    else:
        assert data["value"] is None


@pytest.mark.parametrize(
    "path,code,status",
    [
        ("ffmc", "NoSuchKey", 404),
        ("ffmc", "InternalError", 502),
        ("ffmc/value", "NoSuchKey", 404),
        ("ffmc/value", "InternalError", 502),
        ("values", "InternalError", 502),
    ],
)
def test_object_store_errors(client, storage, path, code, status):
    method = storage[0].stream if path == "ffmc" else storage[0].read_object
    method.side_effect = s3_error(code)
    response = client.get(f"{BASE_URL}/fwi/{FOR_DATE}/{path}", params=COORDINATES)
    assert response.status_code == status


@pytest.mark.parametrize("family", FAMILIES)
def test_family_returns_null_for_a_missing_raster(client, storage, family):
    missing = FAMILIES[family][-1]
    del storage[1][expected_key(missing)]
    response = client.get(f"{BASE_URL}/{family}/{FOR_DATE}/values", params=COORDINATES)
    assert response.status_code == 200
    data = response.json()
    assert data[missing] is None
    assert data["unavailable"] == [missing]
    assert all(data[parameter] is not None for parameter in FAMILIES[family][:-1])


@pytest.mark.parametrize(
    "path,params",
    [
        (f"fwi/{FOR_DATE}/temperature", {}),
        (f"fbp/{FOR_DATE}/ffmc/value", COORDINATES),
        (f"weather/{FOR_DATE}/hffmc", {}),
        ("fwi/2026-02-30/ffmc", {}),
        (f"fwi/{FOR_DATE}/ffmc", {"run_type": "invalid"}),
        (f"fbp/{FOR_DATE}/hfi/value", {**COORDINATES, "run_type": "invalid"}),
        (f"weather/{FOR_DATE}/values", {**COORDINATES, "run_type": "invalid"}),
        (f"fwi/{FOR_DATE}/ffmc/value", {}),
        (f"weather/{FOR_DATE}/values", {"lat": 49.5}),
        (f"fbp/{FOR_DATE}/hfi/value", {"lat": 91, "lon": -123.5}),
        (f"weather/{FOR_DATE}/values", {"lat": 49.5, "lon": -181}),
        (f"fwi/{FOR_DATE}/ffmc/value", {"lat": "nan", "lon": -123.5}),
    ],
)
def test_rejects_invalid_requests(client, storage, path, params):
    assert client.get(f"{BASE_URL}/{path}", params=params).status_code == 422
    storage[0].read_object.assert_not_awaited()
    storage[0].stream.assert_not_awaited()


@pytest.mark.parametrize("run_type", ["actual", "forecast"])
def test_grass_curing_selects_newest_success_across_listing_pages(client, storage, run_type):
    s3_client, objects = storage
    oldest = manifest_key(run_type)
    newest_success = manifest_key(run_type, "01")
    newest_failure = manifest_key(run_type, "02")
    objects[oldest] = manifest_bytes(run_type, grass_curing="missing")
    objects[newest_success] = manifest_bytes(run_type)
    objects[newest_failure] = manifest_bytes(run_type, status="failed")
    listing = s3_client.client.list_objects_v2
    listing.side_effect = [
        {"Contents": [{"Key": oldest}], "IsTruncated": True, "NextContinuationToken": "next"},
        {"Contents": [{"Key": newest_success}, {"Key": newest_failure}], "IsTruncated": False},
    ]

    response = client.get(
        f"{BASE_URL}/weather/{FOR_DATE}/grass_curing/value",
        params={**COORDINATES, "run_type": run_type},
    )
    assert response.status_code == 200
    assert response.json()["value"] == 42
    s3_client.read_object.assert_has_awaits(
        [call(newest_failure), call(newest_success), call(archive_key(run_type))]
    )
    prefix = f"sfms_ng/runs/{run_type}/2026/10/13/target-{FOR_DATE}_run-"
    listing.assert_has_awaits(
        [
            call(Bucket="test", Prefix=prefix, MaxKeys=1000),
            call(Bucket="test", Prefix=prefix, MaxKeys=1000, ContinuationToken="next"),
        ]
    )


@pytest.mark.parametrize("missing", ["manifest", "successful_run", "reference", "archive"])
@pytest.mark.parametrize("path", ["grass_curing/value", "values"])
def test_grass_curing_without_archived_run_input(client, storage, raster_bytes, missing, path):
    _, objects = storage
    # the current raster must not substitute for a missing archived run input
    objects["sfms_ng/static/percent_grass_curing.tif"] = raster_bytes
    if missing == "manifest":
        del objects[manifest_key()]
    elif missing == "successful_run":
        objects[manifest_key()] = manifest_bytes(status="failed")
    elif missing == "reference":
        objects[manifest_key(hour="01")] = manifest_bytes(grass_curing="missing")
    else:
        del objects[archive_key()]

    response = client.get(f"{BASE_URL}/weather/{FOR_DATE}/{path}", params=COORDINATES)
    assert response.status_code == (200 if path == "values" else 404)
    if path == "values":
        assert response.json()["unavailable"] == ["grass_curing"]
        assert response.json()["grass_curing"] is None
        assert response.json()["temperature"] == 42.0


def test_forecast_grass_curing_does_not_fall_back_to_actual(client, storage):
    del storage[1][manifest_key("forecast")]
    response = client.get(
        f"{BASE_URL}/weather/{FOR_DATE}/grass_curing/value",
        params={**COORDINATES, "run_type": "forecast"},
    )
    assert response.status_code == 404


@pytest.mark.parametrize(
    "failure",
    ["listing", "reading", "invalid_json", "schema", "date_mismatch", "run_type_mismatch"],
)
@pytest.mark.parametrize("path", ["grass_curing/value", "values"])
def test_grass_curing_returns_502_for_object_store_or_manifest_errors(
    client, storage, failure, path
):
    s3_client, objects = storage
    if failure == "listing":
        s3_client.client.list_objects_v2.side_effect = s3_error("InternalError")
    elif failure == "reading":
        s3_client.read_object.side_effect = s3_error("InternalError")
    elif failure == "invalid_json":
        objects[manifest_key()] = b"not json"
    else:
        body = json.loads(manifest_bytes())
        if failure == "schema":
            body["version"] = 99
        elif failure == "date_mismatch":
            body["for_date"] = "2026-10-12"
        else:
            body["run_type"] = "forecast"
        objects[manifest_key()] = json.dumps(body).encode()

    response = client.get(f"{BASE_URL}/weather/{FOR_DATE}/{path}", params=COORDINATES)
    assert response.status_code == 502


def test_main_api_does_not_serve_ng_rasters():
    from app import main

    client = TestClient(main.app)
    assert client.get(f"{BASE_URL}/fwi/{FOR_DATE}/fwi").status_code == 404


HOURLY_URL = "/api/sfms/v1/hourly"
HOURLY_FAMILIES = {
    "fwi": ("ffmc", "isi", "fwi"),
    "weather": FAMILIES["weather"][:-1],
}
HOURLY_PARAMETERS = [
    (family, parameter)
    for family, parameters in HOURLY_FAMILIES.items()
    for parameter in parameters
]


def hourly_key(parameter, hour=20):
    return f"sfms_ng/actual/hourly/2026/10/13/{hour:02d}/{parameter}_20261013{hour:02d}.tif"


@pytest.fixture
def hourly_storage(storage, raster_bytes):
    for hour in (0, 20, 23):
        for _, parameter in HOURLY_PARAMETERS:
            storage[1][hourly_key(parameter, hour)] = raster_bytes
    return storage


@pytest.mark.parametrize("family,parameter", HOURLY_PARAMETERS)
@pytest.mark.parametrize("hour", [0, 20, 23])
def test_hourly_downloads(client, hourly_storage, raster_bytes, family, parameter, hour):
    response = client.get(f"{HOURLY_URL}/{family}/{FOR_DATE}/{hour}/{parameter}")
    assert response.status_code == 200
    assert response.content == raster_bytes
    assert response.headers["content-type"] == "image/tiff"
    hourly_storage[0].stream.assert_awaited_once_with(hourly_key(parameter, hour), None)


@pytest.mark.parametrize("family,parameter", HOURLY_PARAMETERS)
@pytest.mark.parametrize("run_type", [None, "actual"])
@pytest.mark.parametrize("hour", [0, 20, 23])
def test_hourly_samples(client, hourly_storage, family, parameter, run_type, hour):
    params = {**COORDINATES}
    if run_type:
        params["run_type"] = run_type
    response = client.get(
        f"{HOURLY_URL}/{family}/{FOR_DATE}/{hour}/{parameter}/value", params=params
    )
    assert response.status_code == 200
    assert response.json() == {
        "datetime": f"{FOR_DATE}T{hour:02d}:00:00Z",
        "run_type": "actual",
        "parameter": parameter,
        "latitude": COORDINATES["lat"],
        "longitude": COORDINATES["lon"],
        "value": 42.0,
    }
    hourly_storage[0].read_object.assert_awaited_once_with(hourly_key(parameter, hour))


@pytest.mark.parametrize("family", HOURLY_FAMILIES)
@pytest.mark.parametrize("hour", [0, 20, 23])
def test_hourly_family_values(client, hourly_storage, make_raster_bytes, family, hour):
    values = {p: float(i) for i, p in enumerate(HOURLY_FAMILIES[family], start=1)}
    for parameter, value in values.items():
        hourly_storage[1][hourly_key(parameter, hour)] = make_raster_bytes(value)
    response = client.get(f"{HOURLY_URL}/{family}/{FOR_DATE}/{hour}/values", params=COORDINATES)
    assert response.status_code == 200
    assert response.json() == {
        "datetime": f"{FOR_DATE}T{hour:02d}:00:00Z",
        "run_type": "actual",
        "latitude": COORDINATES["lat"],
        "longitude": COORDINATES["lon"],
        **values,
        "unavailable": [],
    }
    hourly_storage[0].read_object.assert_has_awaits(
        [call(hourly_key(p, hour)) for p in HOURLY_FAMILIES[family]], any_order=True
    )


@pytest.mark.parametrize("family,parameter", [("fwi", "ffmc"), ("weather", "temperature")])
def test_hourly_range(client, hourly_storage, raster_bytes, family, parameter):
    response = client.get(
        f"{HOURLY_URL}/{family}/{FOR_DATE}/20/{parameter}", headers={"Range": "bytes=0-3"}
    )
    assert response.status_code == 206
    assert response.content == raster_bytes[:4]
    assert response.headers["content-range"] == f"bytes 0-3/{len(raster_bytes)}"
    hourly_storage[0].stream.assert_awaited_once_with(hourly_key(parameter), "bytes=0-3")


@pytest.mark.parametrize("path", ["ffmc/value", "values"])
@pytest.mark.parametrize("lat,lon", [(0, 0), (49.5, -122.5), (48.5, -123.5), (48.5, -122.5)])
def test_hourly_null_samples(client, hourly_storage, path, lat, lon):
    response = client.get(f"{HOURLY_URL}/fwi/{FOR_DATE}/20/{path}", params={"lat": lat, "lon": lon})
    assert response.status_code == 200
    data = response.json()
    if path == "values":
        assert all(data[p] is None for p in HOURLY_FAMILIES["fwi"])
        assert data["unavailable"] == []
    else:
        assert data["value"] is None


@pytest.mark.parametrize(
    "path,code,status",
    [
        ("ffmc", "NoSuchKey", 404),
        ("ffmc/value", "NoSuchKey", 404),
        ("ffmc", "InternalError", 502),
        ("ffmc/value", "InternalError", 502),
        ("values", "InternalError", 502),
        ("values", "AccessDenied", 502),
    ],
)
def test_hourly_store_errors(client, hourly_storage, path, code, status):
    method = hourly_storage[0].stream if path == "ffmc" else hourly_storage[0].read_object
    method.side_effect = s3_error(code)
    response = client.get(f"{HOURLY_URL}/fwi/{FOR_DATE}/20/{path}", params=COORDINATES)
    assert response.status_code == status


@pytest.mark.parametrize("family", HOURLY_FAMILIES)
@pytest.mark.parametrize("hour", [0, 20, 23])
def test_hourly_missing_family_raster(client, hourly_storage, family, hour):
    missing = HOURLY_FAMILIES[family][-1]
    del hourly_storage[1][hourly_key(missing, hour)]
    response = client.get(f"{HOURLY_URL}/{family}/{FOR_DATE}/{hour}/values", params=COORDINATES)
    assert response.status_code == 200
    assert response.json()["datetime"] == f"{FOR_DATE}T{hour:02d}:00:00Z"
    assert "date" not in response.json()
    assert "hour" not in response.json()
    assert response.json()["unavailable"] == [missing]
    for parameter in HOURLY_FAMILIES[family]:
        assert response.json()[parameter] == (None if parameter == missing else 42.0)


def test_hourly_weather_without_fwi(client, hourly_storage):
    for parameter in HOURLY_FAMILIES["fwi"]:
        del hourly_storage[1][hourly_key(parameter)]
    assert (
        client.get(f"{HOURLY_URL}/weather/{FOR_DATE}/20/values", params=COORDINATES).status_code
        == 200
    )
    response = client.get(f"{HOURLY_URL}/fwi/{FOR_DATE}/20/values", params=COORDINATES)
    assert response.status_code == 200
    assert response.json()["unavailable"] == list(HOURLY_FAMILIES["fwi"])
    assert all(response.json()[p] is None for p in HOURLY_FAMILIES["fwi"])


@pytest.mark.parametrize(
    "path,params",
    [
        ("fwi/2026-02-30/20/ffmc", {}),
        (f"fwi/{FOR_DATE}/24/ffmc", {}),
        (f"fwi/{FOR_DATE}/-1/ffmc", {}),
        (f"fwi/{FOR_DATE}/20.5/ffmc", {}),
        (f"fwi/{FOR_DATE}/20/dmc", {}),
        (f"weather/{FOR_DATE}/20/grass_curing", {}),
        (f"fwi/{FOR_DATE}/20/ffmc", {"run_type": "forecast"}),
        (f"fwi/{FOR_DATE}/20/ffmc/value", {**COORDINATES, "run_type": "forecast"}),
        (f"weather/{FOR_DATE}/20/values", {**COORDINATES, "run_type": "forecast"}),
        (f"fwi/{FOR_DATE}/20/ffmc/value", {}),
        (f"weather/{FOR_DATE}/20/values", {"lat": 49.5}),
        (f"fwi/{FOR_DATE}/20/ffmc/value", {"lat": 91, "lon": -123.5}),
        (f"weather/{FOR_DATE}/20/values", {"lat": 49.5, "lon": -181}),
        (f"fwi/{FOR_DATE}/20/ffmc/value", {"lat": "nan", "lon": -123.5}),
    ],
)
def test_hourly_invalid_requests(client, storage, path, params):
    assert client.get(f"{HOURLY_URL}/{path}", params=params).status_code == 422
    storage[0].read_object.assert_not_awaited()
    storage[0].stream.assert_not_awaited()


def test_hourly_openapi_and_main_api():
    from app import main

    schema = sfms_main.api.openapi()
    for family in HOURLY_FAMILIES:
        prefix = f"/sfms/v1/hourly/{family}/{{for_date}}/{{hour}}"
        for suffix in ("/values", "/{parameter}/value", "/{parameter}"):
            operation = schema["paths"][prefix + suffix]["get"]
            run_type = next(p for p in operation["parameters"] if p["name"] == "run_type")
            assert run_type["in"] == "query"
            assert run_type["schema"]["const"] == "actual"
            assert run_type["schema"]["default"] == "actual"
            assert run_type["required"] is False
            if suffix != "/{parameter}":
                response_schema = operation["responses"]["200"]["content"]["application/json"][
                    "schema"
                ]
                model = schema["components"]["schemas"][response_schema["$ref"].rsplit("/", 1)[-1]]
                assert model["properties"]["datetime"]["format"] == "date-time"
                assert "datetime" in model["required"]
                assert "for_datetime" not in model["properties"]
                assert "date" not in model["properties"]
                assert "hour" not in model["properties"]
    assert TestClient(main.app).get(f"{HOURLY_URL}/fwi/{FOR_DATE}/20/ffmc").status_code == 404


@pytest.mark.parametrize("family", HOURLY_FAMILIES)
@pytest.mark.parametrize("suffix", ["/values", "/{parameter}/value", "/{parameter}"])
@pytest.mark.parametrize("run_type,status", [(None, 200), ("actual", 200), ("forecast", 422)])
def test_hourly_run_type_validation(client, hourly_storage, family, suffix, run_type, status):
    parameter = HOURLY_FAMILIES[family][0]
    path = suffix.format(parameter=parameter)
    params = {**COORDINATES}
    if run_type:
        params["run_type"] = run_type
    response = client.get(f"{HOURLY_URL}/{family}/{FOR_DATE}/20{path}", params=params)
    assert response.status_code == status
    if status == 422:
        hourly_storage[0].read_object.assert_not_awaited()
        hourly_storage[0].stream.assert_not_awaited()


@pytest.mark.parametrize("family", FAMILIES)
def test_openapi_values_documents_null_instead_of_404(family):
    paths = sfms_main.api.openapi()["paths"]
    values = paths[f"/sfms/v1/daily/{family}/{{for_date}}/values"]["get"]
    single = paths[f"/sfms/v1/daily/{family}/{{for_date}}/{{parameter}}/value"]["get"]
    assert "404" not in values["responses"]
    assert "404" in single["responses"]
    schema = values["responses"]["200"]["content"]["application/json"]["schema"]
    model = sfms_main.api.openapi()["components"]["schemas"][schema["$ref"].rsplit("/", 1)[-1]]
    assert model["properties"]["date"]["format"] == "date"
    assert "datetime" not in model["properties"]


@pytest.mark.parametrize("family", FAMILIES)
@pytest.mark.parametrize("run_type", ["actual", "forecast"])
def test_daily_family_all_missing(client, storage, family, run_type):
    storage[1].clear()
    response = client.get(
        f"{BASE_URL}/{family}/{FOR_DATE}/values", params={**COORDINATES, "run_type": run_type}
    )
    assert response.status_code == 200
    assert response.json()["unavailable"] == list(FAMILIES[family])
    assert all(response.json()[p] is None for p in FAMILIES[family])


@pytest.mark.parametrize("family", HOURLY_FAMILIES)
@pytest.mark.parametrize("hour", [0, 20, 23])
def test_hourly_family_all_missing(client, hourly_storage, family, hour):
    hourly_storage[1].clear()
    response = client.get(f"{HOURLY_URL}/{family}/{FOR_DATE}/{hour}/values", params=COORDINATES)
    assert response.status_code == 200
    assert response.json()["datetime"] == f"{FOR_DATE}T{hour:02d}:00:00Z"
    assert "date" not in response.json()
    assert "hour" not in response.json()
    assert response.json()["unavailable"] == list(HOURLY_FAMILIES[family])
    assert all(response.json()[p] is None for p in HOURLY_FAMILIES[family])


@pytest.mark.parametrize(
    "cadence,family",
    [
        *[("daily", family) for family in FAMILIES],
        *[("hourly", family) for family in HOURLY_FAMILIES],
    ],
)
def test_family_distinguishes_missing_rasters_from_nodata(
    client, hourly_storage, make_raster_bytes, cadence, family
):
    parameters = FAMILIES[family] if cadence == "daily" else HOURLY_FAMILIES[family]
    key = expected_key if cadence == "daily" else hourly_key
    missing = parameters[0]
    nodata = parameters[1]
    del hourly_storage[1][key(missing)]
    hourly_storage[1][key(nodata)] = make_raster_bytes(-9999)
    path = (
        f"{BASE_URL}/{family}/{FOR_DATE}"
        if cadence == "daily"
        else f"{HOURLY_URL}/{family}/{FOR_DATE}/20"
    )
    response = client.get(f"{path}/values", params=COORDINATES)
    assert response.status_code == 200
    assert response.json()["unavailable"] == [missing]
    assert response.json()[missing] is None
    assert response.json()[nodata] is None
    assert response.json()[parameters[-1]] == 42.0


@pytest.mark.parametrize("family", HOURLY_FAMILIES)
def test_hourly_openapi_missing_raster_responses(family):
    paths = sfms_main.api.openapi()["paths"]
    prefix = f"/sfms/v1/hourly/{family}/{{for_date}}/{{hour}}"
    assert "404" not in paths[prefix + "/values"]["get"]["responses"]
    assert "404" in paths[prefix + "/{parameter}/value"]["get"]["responses"]
