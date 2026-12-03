from __future__ import print_function

import io
import os
import shutil
import tempfile
import traceback
import unittest
from contextlib import contextmanager

import sfms_api

RESPONSE_BYTES = b"example response data"
CONFIG = {
    "SFMS_API_URL": "https://example.test",
    "SFMS_API_KEY": "test_key",
    "SDE_FEATURE_CLASS_PREFIX": r"C:\GIS\test connection.sde\test_owner.SFMS_",
}


@contextmanager
def patched(target, name, value):
    original = getattr(target, name)
    setattr(target, name, value)
    try:
        yield
    finally:
        setattr(target, name, original)


class Response(io.BytesIO):
    def __init__(self, data=RESPONSE_BYTES, status=200, fail=False):
        io.BytesIO.__init__(self, data)
        self.status = status
        self.fail = fail

    def getcode(self):
        return self.status

    def read(self, size=-1):
        if self.fail and self.tell() > 0:
            raise IOError("Interrupted transfer")
        return io.BytesIO.read(self, size)


class DownloadTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.directory)

    def config_file(self, contents):
        path = os.path.join(self.directory, "config.ini")
        with open(path, "w") as output:
            output.write(contents)
        return path

    def test_config_accepts_comments_whitespace_and_equals_in_key(self):
        path = self.config_file(
            "# API settings\n; comment\n[sfms]\napi_url = https://example.test/ \napi_key = a=b%20=c \n"
            + "sde_feature_class_prefix = "
            + CONFIG["SDE_FEATURE_CLASS_PREFIX"]
            + "\n"
        )
        self.assertEqual(
            sfms_api.load_config(path),
            dict(CONFIG, SFMS_API_KEY="a=b%20=c"),
        )

    def test_missing_configuration_is_rejected(self):
        settings = {
            "api_url": "https://example.test",
            "api_key": "test_key",
            "sde_feature_class_prefix": CONFIG["SDE_FEATURE_CLASS_PREFIX"],
        }
        contents = "[other]\n" + "\n".join("%s=%s" % pair for pair in settings.items())
        with self.assertRaises(ValueError):
            sfms_api.load_config(self.config_file(contents))
        for missing in settings:
            contents = "[sfms]\n" + "\n".join(
                "%s=%s" % (key, value) for key, value in settings.items() if key != missing
            )
            with self.assertRaises(ValueError):
                sfms_api.load_config(self.config_file(contents))

    def test_empty_configuration_settings_are_rejected(self):
        settings = {
            "api_url": "https://example.test",
            "api_key": "test_key",
            "sde_feature_class_prefix": CONFIG["SDE_FEATURE_CLASS_PREFIX"],
        }
        for empty in settings:
            values = dict(settings)
            values[empty] = "   "
            contents = "[sfms]\n" + "\n".join("%s=%s" % pair for pair in values.items())
            with self.assertRaises(ValueError):
                sfms_api.load_config(self.config_file(contents))

    def test_missing_or_unreadable_configuration_is_rejected(self):
        for path in (os.path.join(self.directory, "missing.ini"), self.directory):
            with self.assertRaises(IOError):
                sfms_api.load_config(path)

    def test_invalid_configuration_does_not_expose_values(self):
        for contents in ("secret_without_equals", "[sfms]\nsecret_without_equals"):
            with self.assertRaises(ValueError) as raised:
                sfms_api.load_config(self.config_file(contents))
            self.assertNotIn("secret", str(raised.exception))
            try:
                sfms_api.load_config(self.config_file(contents))
            except ValueError:
                self.assertNotIn("secret_without_equals", traceback.format_exc())

    def test_all_layer_names_dates_headers_and_filenames(self):
        requests = []

        def open_response(request, timeout):
            requests.append((request, timeout))
            return Response()

        with patched(sfms_api, "urlopen", open_response):
            downloaded_rasters = sfms_api.download_daily_rasters("20261105", self.directory, CONFIG)

        expected_layers = (
            ("TEMP", "temperature"),
            ("RH", "relative_humidity"),
            ("PCP", "precipitation"),
            ("WD", "wind_direction"),
            ("WS", "wind_speed"),
        )
        self.assertEqual(len(requests), len(expected_layers))
        self.assertEqual(set(downloaded_rasters), set(name for name, parameter in expected_layers))
        for (layer_name, parameter), pair in zip(expected_layers, requests):
            request, timeout = pair
            self.assertEqual(
                request.get_full_url(),
                "https://example.test/api/sfms/v1/daily/weather/2026-11-05/"
                + parameter
                + "?run_type=actual",
            )
            self.assertEqual(
                dict((key.lower(), value) for key, value in request.header_items()),
                {"x-api-key": "test_key"},
            )
            self.assertEqual(timeout, 60)
            self.assertEqual(
                os.path.basename(downloaded_rasters[layer_name]), layer_name + "20261105.tif"
            )
            with open(downloaded_rasters[layer_name], "rb") as source:
                self.assertEqual(source.read(), RESPONSE_BYTES)

    def test_optional_layer_families_use_the_modernized_routes(self):
        cases = (
            sfms_api.Layer("DR", "fwi", "danger_rating", "DANGER_RATING"),
            sfms_api.Layer("FS", "fbp", "fire_area_30min", "FIRE_SIZE_30_MINUTES"),
            sfms_api.Layer("PC", "weather", "grass_curing", "PERCENT_CURING"),
        )
        for entry in cases:
            requests = []

            def open_response(request, timeout):
                requests.append(request.get_full_url())
                return Response()

            with patched(sfms_api, "DAILY_LAYERS", (entry,)):
                with patched(sfms_api, "urlopen", open_response):
                    downloaded_rasters = sfms_api.download_daily_rasters(
                        "20261105", self.directory, CONFIG
                    )
            self.assertEqual(set(downloaded_rasters), set((entry.name,)))
            self.assertEqual(
                requests,
                [
                    "https://example.test/api/sfms/v1/daily/%s/2026-11-05/%s?run_type=actual"
                    % (entry.family, entry.parameter)
                ],
            )

    def test_invalid_date_or_layer_does_not_make_a_request(self):
        def unexpected_request(*args, **kwargs):
            self.fail("Invalid input reached the API")

        with patched(sfms_api, "urlopen", unexpected_request):
            for date in ("2026-11-05", "20260230", "2026115"):
                with self.assertRaises(ValueError):
                    sfms_api.download_daily_raster("TEMP", date, self.directory, CONFIG)
            with self.assertRaises(KeyError):
                sfms_api.download_daily_raster("DR", "20261105", self.directory, CONFIG)

    def test_http_errors_except_missing_raster_fail_without_a_file(self):
        for status in (401, 403, 429, 502):

            def rejected(request, timeout):
                raise sfms_api.HTTPError(request.get_full_url(), status, "Rejected", {}, None)

            with patched(sfms_api, "urlopen", rejected):
                with self.assertRaises(RuntimeError) as raised:
                    sfms_api.download_daily_raster("TEMP", "20261105", self.directory, CONFIG)
            self.assertIn(str(status), str(raised.exception))
            self.assertNotIn(CONFIG["SFMS_API_KEY"], str(raised.exception))
            self.assertEqual(os.listdir(self.directory), [])

    def test_missing_rasters_are_closed_and_skipped(self):
        for missing in (
            ("temperature",),
            ("temperature", "relative_humidity", "precipitation", "wind_direction", "wind_speed"),
        ):
            errors = []
            requests = []

            def response(request, timeout):
                url = request.get_full_url()
                requests.append(url)
                if any("/" + parameter + "?" in url for parameter in missing):
                    error = sfms_api.HTTPError(url, 404, "Missing", {}, Response())
                    errors.append(error)
                    raise error
                return Response()

            with patched(sfms_api, "urlopen", response):
                downloaded_rasters = sfms_api.download_daily_rasters(
                    "20261105", self.directory, CONFIG
                )
            self.assertEqual(len(requests), 5)
            self.assertEqual(len(downloaded_rasters), 5 - len(missing))
            self.assertNotIn("TEMP", downloaded_rasters)
            self.assertTrue(all(error.fp.closed for error in errors))

    def test_connection_failure_does_not_use_an_existing_download(self):
        path = os.path.join(self.directory, "TEMP20261105.tif")
        with open(path, "wb") as output:
            output.write(b"old raster")

        def rejected(request, timeout):
            raise sfms_api.URLError("Unavailable")

        with patched(sfms_api, "urlopen", rejected):
            with self.assertRaises(RuntimeError):
                sfms_api.download_daily_raster("TEMP", "20261105", self.directory, CONFIG)
        with open(path, "rb") as source:
            self.assertEqual(source.read(), b"old raster")

    def test_failed_responses_are_closed(self):
        responses = (
            Response(status=206),
            Response(fail=True),
        )
        for response in responses:
            with patched(sfms_api, "urlopen", lambda request, timeout: response):
                with self.assertRaises((ValueError, IOError)):
                    sfms_api.download_daily_raster("TEMP", "20261105", self.directory, CONFIG)
            self.assertTrue(response.closed)
            if response.status != 200:
                self.assertEqual(os.listdir(self.directory), [])
            else:
                with open(os.path.join(self.directory, "TEMP20261105.tif"), "rb") as source:
                    self.assertEqual(source.read(), RESPONSE_BYTES)


if __name__ == "__main__":
    unittest.main()
