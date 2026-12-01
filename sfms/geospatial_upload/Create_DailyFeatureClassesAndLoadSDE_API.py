from __future__ import print_function

import datetime
import os
import sys

import arcpy
from sfms_api import DAILY_LAYERS

arcpy.gp.logHistory = False
arcpy.CheckOutExtension("3D")

ShapefileDir = "E:\\SFMS\\DailyShapefiles"
DispatchDir = "E:\\SFMS\\DailyFeatureClasses"
ReMapFGDB = "E:\\SFMS\\DailyFeatureClasses\\RasterReMapTables.gdb"

arcpy.env.overwriteOutput = True

now = datetime.datetime.now()
YYYYMMDD = now.strftime("%Y%m%d")
HH = now.strftime("%H")

if arcpy.GetArgumentCount() > 0:
    print("Using date/time from command line")
    YYYYMMDD = arcpy.GetParameterAsText(0)
    HH = arcpy.GetParameterAsText(1)
else:
    print("Using current date/time")
print("Processing date: ", YYYYMMDD, "Hour: ", HH)

DispatchGDBName = "SFMSDaily_" + YYYYMMDD + HH + ".gdb"
DispatchGDB = DispatchDir + "\\" + DispatchGDBName
BCWS_SDE = "Database Connections\\WMBSDEP1.nrs.bcgov - FMLOADER.sde\\sde.FMLOADER.SFMS_"

if not arcpy.Exists(DispatchGDB):
    print("SFMS fGDB ", DispatchGDB, " does not exist")
    sys.exit(1)

for file in os.listdir(DispatchGDB):
    if file.endswith(".lock"):
        print("SFMS fGDB ", DispatchGDB, " is in use by another process")
        print("Lock file: ", file)
        sys.exit(1)

sfmsTOsde = dict((layer.name, layer.sde_name) for layer in DAILY_LAYERS)

# clear enabled exports even when their input rasters are missing
for layer in DAILY_LAYERS:
    DispatchShp = ShapefileDir + "\\" + layer.sde_name + ".shp"
    if arcpy.Exists(DispatchShp):
        arcpy.Delete_management(DispatchShp)

for layer in DAILY_LAYERS:
    TIF = layer.name
    OutGrid = DispatchGDB + "\\" + TIF + "_" + YYYYMMDD
    sdeFC = BCWS_SDE + sfmsTOsde[TIF]
    if arcpy.Exists(sdeFC):
        print("Deleting features for: ", sdeFC)
        arcpy.TruncateTable_management(sdeFC)

    if not arcpy.Exists(OutGrid):
        print("Raster missing, skipping", TIF, "for", YYYYMMDD)
        continue
    print("Processing ", TIF, " for ", YYYYMMDD)

    ReMapTable = ReMapFGDB + "\\" + TIF + "_reclass"
    ReclassedGrid = DispatchGDB + "\\" + TIF + "_Reclassed"
    print("Reclass raster")
    arcpy.ReclassByTable_3d(
        OutGrid, ReMapTable, "FROM_VALUE", "TO_VALUE", "CODE", ReclassedGrid, "DATA"
    )

    OutPolygons = DispatchGDB + "\\" + TIF + "_Polygon"
    print("Convert to polygon")
    arcpy.RasterToPolygon_conversion(ReclassedGrid, OutPolygons, "NO_SIMPLIFY", "")

    print("Add attributes to polygons")
    arcpy.JoinField_management(
        OutPolygons, "gridcode", ReMapTable, "CODE", ["VALUE", "LABEL", "FGND", "BKND"]
    )

    arcpy.AddField_management(OutPolygons, "SFMS_DATE", "TEXT", "", "", "8", "", "NULLABLE", "")
    arcpy.AddField_management(OutPolygons, "SFMS_HOUR", "TEXT", "", "", "4", "", "NULLABLE", "")
    arcpy.AddField_management(OutPolygons, "grid_code", "LONG", "9", "", "", "", "NULLABLE", "")

    sfmsDate = str(YYYYMMDD)
    arcpy.CalculateField_management(OutPolygons, "SFMS_DATE", repr(sfmsDate), "PYTHON")
    sfmsHour = str(HH) + "00"
    arcpy.CalculateField_management(OutPolygons, "SFMS_HOUR", repr(sfmsHour), "PYTHON")
    arcpy.CalculateField_management(OutPolygons, "grid_code", "!gridcode!", "PYTHON")

    if arcpy.Exists(sdeFC):
        print("Loading features for: ", sdeFC)
        arcpy.Append_management(OutPolygons, sdeFC, "NO_TEST")

    DispatchShp = ShapefileDir + "\\" + sfmsTOsde[TIF] + ".shp"
    print("Projecting ", TIF, " to shapefile")
    arcpy.Project_management(
        OutPolygons,
        DispatchShp,
        'GEOGCS["GCS_North_American_1983",DATUM["D_North_American_1983",'
        'SPHEROID["GRS_1980",6378137.0,298.257222101]],PRIMEM["Greenwich",0.0],'
        'UNIT["Degree",0.0174532925199433],AUTHORITY["EPSG",4269]]',
    )

print("Create Daily API Feature Class and Load SDE completed")
