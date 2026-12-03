from __future__ import print_function

import io
import os
import runpy
import shutil
import sys
import tempfile
import traceback
import types
import unittest
from contextlib import contextmanager

try:
    from StringIO import StringIO
except ImportError:
    from io import StringIO

import sfms_api

RESPONSE_BYTES = b"example response data"
CONFIG = {
    "SFMS_API_URL": "https://example.test",
    "SFMS_API_KEY": "test_key",
    "SDE_FEATURE_CLASS_PREFIX": r"C:\GIS\test connection.sde\test_owner.SFMS_",
}
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
MISSING = object()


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
        for contents in (
            "[other]\napi_url=https://example.test\napi_key=test\n",
            "[sfms]\napi_url=https://example.test\n",
            "[sfms]\napi_key=test\n",
            "[sfms]\napi_url=https://example.test\napi_key=   \n",
            "[sfms]\napi_url=\napi_key=test\n",
            "[sfms]\napi_url=https://example.test\napi_key=test\n",
            "[sfms]\napi_url=https://example.test\napi_key=test\nsde_feature_class_prefix=   \n",
        ):
            with self.assertRaises(ValueError):
                sfms_api.load_config(self.config_file(contents))

    def test_empty_api_settings_with_valid_sde_are_rejected(self):
        for option in ("api_url", "api_key"):
            contents = "[sfms]\napi_url=https://example.test\napi_key=test\n"
            contents = contents.replace(
                option + "=" + ("test" if option == "api_key" else "https://example.test"),
                option + "=",
            )
            contents += "sde_feature_class_prefix=" + CONFIG["SDE_FEATURE_CLASS_PREFIX"] + "\n"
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

        self.assertEqual(len(requests), 5)
        self.assertEqual(set(downloaded_rasters), set(("TEMP", "RH", "PCP", "WD", "WS")))
        for layer, pair in zip(sfms_api.DAILY_LAYERS, requests):
            request, timeout = pair
            self.assertEqual(
                request.get_full_url(),
                "https://example.test/api/sfms/v1/daily/weather/2026-11-05/"
                + layer.parameter
                + "?run_type=actual",
            )
            self.assertEqual(
                dict((key.lower(), value) for key, value in request.header_items()),
                {"x-api-key": "test_key"},
            )
            self.assertEqual(timeout, 60)
            self.assertEqual(
                os.path.basename(downloaded_rasters[layer.name]), layer.name + "20261105.tif"
            )
            with open(downloaded_rasters[layer.name], "rb") as source:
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

    def test_response_bytes_are_saved_without_format_checks(self):
        for body in (b"", b"arbitrary response bytes", b"\x00" * (128 * 1024)):
            response = Response(body)
            with patched(sfms_api, "urlopen", lambda request, timeout: response):
                path = sfms_api.download_daily_raster("TEMP", "20261105", self.directory, CONFIG)
            with open(path, "rb") as source:
                self.assertEqual(source.read(), body)
            os.remove(path)


class Namespace(object):
    pass


class FakeArcPy(types.ModuleType):
    def __init__(self, missing=None, failure=None, events=None):
        types.ModuleType.__init__(self, "arcpy")
        self.gp = Namespace()
        self.env = Namespace()
        self.events = [] if events is None else events
        self.missing = missing
        self.failure = failure

    def GetArgumentCount(self):
        return 2

    def GetParameterAsText(self, index):
        return ("20261105", "08")[index]

    def Exists(self, path):
        self.events.append(("Exists", (path,)))
        return self.missing is None or self.missing not in path

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)

        def call(*args):
            self.events.append((name, args))
            if name == self.failure:
                raise RuntimeError("Simulated ArcPy failure")

        return call


class ScriptTests(unittest.TestCase):
    def execute(self, script, arcpy):
        original = sys.modules.get("arcpy", MISSING)
        sys.modules["arcpy"] = arcpy
        try:
            with patched(sys, "stdout", StringIO()):
                with patched(os, "listdir", lambda path: []):
                    with patched(sfms_api, "load_config", self.load_config):
                        return runpy.run_path(os.path.join(SCRIPT_DIR, script), run_name="__main__")
        finally:
            if original is MISSING:
                del sys.modules["arcpy"]
            else:
                sys.modules["arcpy"] = original

    def load_config(self, path):
        self.assertEqual(path, os.path.join(SCRIPT_DIR, "config.ini"))
        return CONFIG

    def prepare(self, arcpy, download):
        with patched(sfms_api, "download_daily_rasters", download):
            return self.execute("copy_sfms_tifs_to_fgdb_api.py", arcpy)

    def test_loader_uses_configured_sde_prefix(self):
        custom_config = dict(
            CONFIG, SDE_FEATURE_CLASS_PREFIX=r"\\test-server\GIS\test.sde\owner.SFMS_"
        )
        arcpy = FakeArcPy()
        with patched(self, "load_config", lambda path: custom_config):
            self.execute("create_daily_feature_classes_and_load_sde_api.py", arcpy)
        targets = [args[0] for name, args in arcpy.events if name == "TruncateTable_management"]
        self.assertEqual(
            targets,
            [
                custom_config["SDE_FEATURE_CLASS_PREFIX"] + layer.sde_name
                for layer in sfms_api.DAILY_LAYERS
            ],
        )

    def test_invalid_loader_config_stops_before_arcpy_changes(self):
        def invalid_config(path):
            raise ValueError("Invalid SFMS configuration")

        arcpy = FakeArcPy()
        with patched(self, "load_config", invalid_config):
            with self.assertRaises(ValueError):
                self.execute("create_daily_feature_classes_and_load_sde_api.py", arcpy)
        self.assertEqual(arcpy.events, [])

    def test_downloads_precede_gdb_changes_and_projection_arguments_match(self):
        arcpy = FakeArcPy()
        download_dirs = []

        def download(date, directory, config):
            self.assertEqual(date, "20261105")
            download_dirs.append(directory)
            arcpy.events.append(("download", ()))
            return dict(
                (layer.name, os.path.join(directory, layer.name + date + ".tif"))
                for layer in sfms_api.DAILY_LAYERS
            )

        self.prepare(arcpy, download)
        names = [name for name, args in arcpy.events]
        self.assertLess(names.index("download"), names.index("Delete_management"))
        self.assertLess(names.index("download"), names.index("CreateFileGDB_management"))
        projections = [args for name, args in arcpy.events if name == "ProjectRaster_management"]
        self.assertEqual(len(projections), 5)
        for layer, args in zip(sfms_api.DAILY_LAYERS, projections):
            self.assertTrue(
                args[1].endswith("SFMSDaily_2026110508.gdb\\" + layer.name + "_20261105")
            )
            self.assertEqual(
                args[2:],
                (
                    "E:\\SFMS\\DailyFeatureClasses\\NAD_1983_BC_Environment_Albers.prj",
                    "",
                    "",
                    "",
                    "",
                    "",
                ),
            )
        self.assertFalse(os.path.exists(download_dirs[0]))

    def test_failed_download_preserves_gdb_and_cleans_temp_directory(self):
        arcpy = FakeArcPy()
        download_dirs = []
        real_download = sfms_api.download_daily_rasters
        response = Response(fail=True)

        def download(date, directory, config):
            download_dirs.append(directory)
            return real_download(date, directory, config)

        with patched(sfms_api, "urlopen", lambda request, timeout: response):
            with self.assertRaises(IOError):
                self.prepare(arcpy, download)
        self.assertEqual(arcpy.events, [])
        self.assertFalse(os.path.exists(download_dirs[0]))
        self.assertTrue(response.closed)

    def test_projection_failure_cleans_temp_directory(self):
        arcpy = FakeArcPy(failure="ProjectRaster_management")
        download_dirs = []

        def download(date, directory, config):
            download_dirs.append(directory)
            return dict((layer.name, layer.name + ".tif") for layer in sfms_api.DAILY_LAYERS)

        with self.assertRaises(RuntimeError):
            self.prepare(arcpy, download)
        self.assertFalse(os.path.exists(download_dirs[0]))

    def test_missing_raster_clears_outputs_and_continues(self):
        arcpy = FakeArcPy(missing="TEMP_20261105")
        self.execute("create_daily_feature_classes_and_load_sde_api.py", arcpy)
        self.assertEqual(sum(name == "TruncateTable_management" for name, args in arcpy.events), 5)
        self.assertEqual(sum(name == "Delete_management" for name, args in arcpy.events), 5)
        appends = [args for name, args in arcpy.events if name == "Append_management"]
        self.assertEqual(len(appends), 4)
        self.assertFalse(any("TEMPERATURE" in args[1] for args in appends))

    def test_missing_sde_target_skips_append_but_exports_shapefile(self):
        arcpy = FakeArcPy(missing="SFMS_TEMPERATURE")
        self.execute("create_daily_feature_classes_and_load_sde_api.py", arcpy)
        self.assertEqual(sum(name == "Append_management" for name, args in arcpy.events), 4)
        self.assertEqual(sum(name == "Project_management" for name, args in arcpy.events), 5)

    def test_partial_or_empty_downloads_project_only_available_rasters(self):
        for downloaded_rasters in ({}, {"TEMP": "temperature.tif"}):
            arcpy = FakeArcPy()
            self.prepare(arcpy, lambda date, directory, config: downloaded_rasters)
            self.assertTrue(any(name == "CreateFileGDB_management" for name, args in arcpy.events))
            self.assertEqual(
                sum(name == "ProjectRaster_management" for name, args in arcpy.events),
                len(downloaded_rasters),
            )

    def test_all_missing_rasters_clear_all_enabled_outputs(self):
        arcpy = FakeArcPy()
        original_exists = arcpy.Exists
        arcpy.Exists = lambda path: original_exists(path) and not path.endswith("_20261105")
        self.execute("create_daily_feature_classes_and_load_sde_api.py", arcpy)
        self.assertEqual(sum(name == "TruncateTable_management" for name, args in arcpy.events), 5)
        self.assertEqual(sum(name == "Delete_management" for name, args in arcpy.events), 5)
        self.assertFalse(
            any(
                name in ("Append_management", "ReclassByTable_3d", "Project_management")
                for name, args in arcpy.events
            )
        )

    def test_loader_preserves_processing_settings_and_limits_publication(self):
        arcpy = FakeArcPy()
        result = self.execute("create_daily_feature_classes_and_load_sde_api.py", arcpy)
        events = arcpy.events
        truncations = [args[0] for name, args in events if name == "TruncateTable_management"]
        self.assertEqual(
            set(truncations),
            set(
                result["SDE_FEATURE_CLASS_PREFIX"] + name
                for name in result["sde_names_by_layer"].values()
            ),
        )
        self.assertEqual(len(truncations), 5)
        self.assertEqual(len([1 for name, args in events if name == "Delete_management"]), 5)
        for index, pair in enumerate(events):
            name, args = pair
            if name == "TruncateTable_management":
                self.assertEqual(events[index - 1][0], "Exists")
                self.assertEqual(events[index + 1][0], "Exists")
            elif name == "ReclassByTable_3d":
                self.assertEqual(args[2:5], ("FROM_VALUE", "TO_VALUE", "CODE"))
                self.assertEqual(args[6], "DATA")
            elif name == "RasterToPolygon_conversion":
                self.assertEqual(args[2:], ("NO_SIMPLIFY", ""))
            elif name == "JoinField_management":
                self.assertEqual(args[1], "gridcode")
                self.assertEqual(args[3:], ("CODE", ["VALUE", "LABEL", "FGND", "BKND"]))
            elif name == "CalculateField_management" and args[1] in ("SFMS_DATE", "SFMS_HOUR"):
                self.assertEqual(eval(args[2]), "20261105" if args[1] == "SFMS_DATE" else "0800")
                self.assertEqual(args[3], "PYTHON")
            elif name == "Delete_management":
                self.assertTrue(args[0].endswith(".shp"))
                self.assertEqual(events[index - 1][0], "Exists")
                first_truncate = next(
                    i for i, event in enumerate(events) if event[0] == "TruncateTable_management"
                )
                self.assertLess(index, first_truncate)
            elif name == "Project_management":
                self.assertIn('AUTHORITY["EPSG",4269]', args[2])

    def test_disabled_layers_are_not_checked_or_published(self):
        arcpy = FakeArcPy()
        self.execute("create_daily_feature_classes_and_load_sde_api.py", arcpy)
        targets = [
            args[0].rsplit("\\", 1)[-1]
            for name, args in arcpy.events
            if name == "TruncateTable_management"
        ]
        self.assertEqual(
            targets,
            [
                "test_owner.SFMS_TEMPERATURE",
                "test_owner.SFMS_RELATIVE_HUMIDITY",
                "test_owner.SFMS_PRECIPITATION",
                "test_owner.SFMS_WIND_DIRECTION",
                "test_owner.SFMS_WIND_SPEED",
            ],
        )
        paths = [
            args[0]
            for name, args in arcpy.events
            if name in ("Exists", "Delete_management", "Append_management")
        ]
        for disabled in ("FFMC", "FINE_FUEL_MOISTURE_CODE", "PC_reclass", "PERCENT_CURING", "WIPP"):
            self.assertFalse(any(disabled in path for path in paths))

    def test_enabling_one_entry_updates_both_scripts(self):
        entry = sfms_api.Layer("FS", "fbp", "fire_area_30min", "FIRE_SIZE_30_MINUTES")
        arcpy = FakeArcPy()

        def download(date, directory, config):
            return {"FS": os.path.join(directory, "FS" + date + ".tif")}

        with patched(sfms_api, "DAILY_LAYERS", (entry,)):
            self.prepare(arcpy, download)
            self.execute("create_daily_feature_classes_and_load_sde_api.py", arcpy)
        projections = [args for name, args in arcpy.events if name == "ProjectRaster_management"]
        self.assertEqual(len(projections), 1)
        self.assertTrue(projections[0][1].endswith("FS_20261105"))
        targets = [args[0] for name, args in arcpy.events if name == "TruncateTable_management"]
        self.assertEqual(len(targets), 1)
        self.assertTrue(targets[0].endswith("SFMS_FIRE_SIZE_30_MINUTES"))

    def test_failed_processing_leaves_target_and_shapefiles_cleared(self):
        for failure in (
            "ReclassByTable_3d",
            "RasterToPolygon_conversion",
            "JoinField_management",
            "CalculateField_management",
        ):
            arcpy = FakeArcPy(failure=failure)
            with self.assertRaises(RuntimeError):
                self.execute("create_daily_feature_classes_and_load_sde_api.py", arcpy)
            self.assertEqual(
                sum(name == "TruncateTable_management" for name, args in arcpy.events), 1
            )
            self.assertEqual(sum(name == "Delete_management" for name, args in arcpy.events), 5)

    def test_append_failure_leaves_shapefiles_cleared(self):
        arcpy = FakeArcPy(failure="Append_management")
        with self.assertRaises(RuntimeError):
            self.execute("create_daily_feature_classes_and_load_sde_api.py", arcpy)
        self.assertEqual(sum(name == "Delete_management" for name, args in arcpy.events), 5)


if __name__ == "__main__":
    unittest.main()
