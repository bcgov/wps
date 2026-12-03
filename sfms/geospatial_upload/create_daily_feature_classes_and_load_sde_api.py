from __future__ import print_function

import datetime
import os
import sys

import arcpy
from sfms_api import DAILY_LAYERS, load_config

SHAPEFILE_DIR = "E:\\SFMS\\DailyShapefiles"
DISPATCH_DIR = "E:\\SFMS\\DailyFeatureClasses"
REMAP_GDB = "E:\\SFMS\\DailyFeatureClasses\\RasterReMapTables.gdb"

API_CONFIG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.ini")

config = load_config(API_CONFIG_FILE)
SDE_FEATURE_CLASS_PREFIX = config["SDE_FEATURE_CLASS_PREFIX"]

arcpy.gp.logHistory = False
arcpy.CheckOutExtension("3D")
arcpy.env.overwriteOutput = True

now = datetime.datetime.now()
raster_date = now.strftime("%Y%m%d")
processing_hour = now.strftime("%H")

if arcpy.GetArgumentCount() > 0:
    print("Using date/time from command line")
    raster_date = arcpy.GetParameterAsText(0)
    processing_hour = arcpy.GetParameterAsText(1)
else:
    print("Using current date/time")
print("Processing date: ", raster_date, "Hour: ", processing_hour)

dispatch_gdb_name = "SFMSDaily_" + raster_date + processing_hour + ".gdb"
dispatch_gdb = DISPATCH_DIR + "\\" + dispatch_gdb_name

if not arcpy.Exists(dispatch_gdb):
    print("SFMS fGDB ", dispatch_gdb, " does not exist")
    sys.exit(1)

for filename in os.listdir(dispatch_gdb):
    if filename.endswith(".lock"):
        print("SFMS fGDB ", dispatch_gdb, " is in use by another process")
        print("Lock file: ", filename)
        sys.exit(1)

sde_names_by_layer = dict((layer.name, layer.sde_name) for layer in DAILY_LAYERS)

# clear enabled exports even when their input rasters are missing
for layer in DAILY_LAYERS:
    dispatch_shapefile_path = SHAPEFILE_DIR + "\\" + layer.sde_name + ".shp"
    if arcpy.Exists(dispatch_shapefile_path):
        arcpy.Delete_management(dispatch_shapefile_path)

for layer in DAILY_LAYERS:
    layer_name = layer.name
    projected_raster_path = dispatch_gdb + "\\" + layer_name + "_" + raster_date
    sde_feature_class = SDE_FEATURE_CLASS_PREFIX + sde_names_by_layer[layer_name]
    if arcpy.Exists(sde_feature_class):
        print("Deleting features for: ", sde_feature_class)
        arcpy.TruncateTable_management(sde_feature_class)

    if not arcpy.Exists(projected_raster_path):
        print("Raster missing, skipping", layer_name, "for", raster_date)
        continue
    print("Processing ", layer_name, " for ", raster_date)

    remap_table = REMAP_GDB + "\\" + layer_name + "_reclass"
    reclassified_raster_path = dispatch_gdb + "\\" + layer_name + "_Reclassed"
    print("Reclass raster")
    arcpy.ReclassByTable_3d(
        projected_raster_path,
        remap_table,
        "FROM_VALUE",
        "TO_VALUE",
        "CODE",
        reclassified_raster_path,
        "DATA",
    )

    polygon_features = dispatch_gdb + "\\" + layer_name + "_Polygon"
    print("Convert to polygon")
    arcpy.RasterToPolygon_conversion(reclassified_raster_path, polygon_features, "NO_SIMPLIFY", "")

    print("Add attributes to polygons")
    arcpy.JoinField_management(
        polygon_features, "gridcode", remap_table, "CODE", ["VALUE", "LABEL", "FGND", "BKND"]
    )

    arcpy.AddField_management(
        polygon_features, "SFMS_DATE", "TEXT", "", "", "8", "", "NULLABLE", ""
    )
    arcpy.AddField_management(
        polygon_features, "SFMS_HOUR", "TEXT", "", "", "4", "", "NULLABLE", ""
    )
    arcpy.AddField_management(
        polygon_features, "grid_code", "LONG", "9", "", "", "", "NULLABLE", ""
    )

    sfms_date = str(raster_date)
    arcpy.CalculateField_management(polygon_features, "SFMS_DATE", repr(sfms_date), "PYTHON")
    sfms_hour = str(processing_hour) + "00"
    arcpy.CalculateField_management(polygon_features, "SFMS_HOUR", repr(sfms_hour), "PYTHON")
    arcpy.CalculateField_management(polygon_features, "grid_code", "!gridcode!", "PYTHON")

    if arcpy.Exists(sde_feature_class):
        print("Loading features for: ", sde_feature_class)
        arcpy.Append_management(polygon_features, sde_feature_class, "NO_TEST")

    dispatch_shapefile_path = SHAPEFILE_DIR + "\\" + sde_names_by_layer[layer_name] + ".shp"
    print("Projecting ", layer_name, " to shapefile")
    arcpy.Project_management(
        polygon_features,
        dispatch_shapefile_path,
        'GEOGCS["GCS_North_American_1983",DATUM["D_North_American_1983",'
        'SPHEROID["GRS_1980",6378137.0,298.257222101]],PRIMEM["Greenwich",0.0],'
        'UNIT["Degree",0.0174532925199433],AUTHORITY["EPSG",4269]]',
    )

print("Create Daily API Feature Class and Load SDE completed")
