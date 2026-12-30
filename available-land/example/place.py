# SPDX-License-Identifier: MIT
"""Makes the three regions of the example, and their land cover. Runs in the tool's image.

python3 place.py FOLDER

Each region is a square of 10 by 10 km. The part that is cropland can hold wind: 40 km2 in A,
30 in B, 100 in C. The rest is water. There are no towns.

The run inside Karta (../in-karta) uses three more files: a road from north to south through the
middle of C, heights that are flat, and wind of 7.5 everywhere.
"""

import json
import sys
from pathlib import Path

import numpy as np
from osgeo import gdal, ogr, osr

LEFT, TOP, CELLS = 5_200_000, 4_000_000, 100
CROPLAND = {"A": 40, "B": 30, "C": 100}


def raster(path: Path, cells: np.ndarray, kind: int, margin: int = 0) -> None:
    """With ``margin`` cells more on each side than the regions."""
    system = osr.SpatialReference()
    system.ImportFromEPSG(3035)
    target = gdal.GetDriverByName("GTiff").Create(
        str(path), cells.shape[1], cells.shape[0], 1, kind
    )
    target.SetGeoTransform((LEFT - margin * 100, 100, 0, TOP + margin * 100, 0, -100))
    target.SetSpatialRef(system)
    target.GetRasterBand(1).SetNoDataValue(255)
    target.GetRasterBand(1).WriteArray(cells)
    target.Close()


def main(folder: Path) -> None:
    gdal.UseExceptions()
    ogr.UseExceptions()
    system = osr.SpatialReference()
    system.ImportFromEPSG(3035)
    system.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    cells = np.full((CELLS, CELLS * len(CROPLAND)), 80, dtype=np.uint8)
    regions = gdal.GetDriverByName("GPKG").Create(str(folder / "regions.gpkg"), 0, 0, 0)
    layer = regions.CreateLayer("regions", system, ogr.wkbPolygon)
    layer.CreateField(ogr.FieldDefn("name", ogr.OFTString))
    side = CELLS * 100
    for number, (name, columns) in enumerate(CROPLAND.items()):
        cells[:, number * CELLS : number * CELLS + columns] = 40
        west, south = LEFT + number * side, TOP - side
        corners = [(0, 0), (side, 0), (side, side), (0, side), (0, 0)]
        ring = ", ".join(f"{west + x} {south + y}" for x, y in corners)
        feature = ogr.Feature(layer.GetLayerDefn())
        feature["name"] = name
        feature.SetGeometryDirectly(ogr.CreateGeometryFromWkt(f"POLYGON (({ring}))"))
        layer.CreateFeature(feature)
    regions.Close()
    roads = gdal.GetDriverByName("GPKG").Create(str(folder / "roads.gpkg"), 0, 0, 0)
    layer = roads.CreateLayer("roads", system, ogr.wkbLineString)
    layer.CreateField(ogr.FieldDefn("name", ogr.OFTString))
    feature = ogr.Feature(layer.GetLayerDefn())
    feature["name"] = "road"
    middle = LEFT + 2.5 * side
    feature.SetGeometryDirectly(
        ogr.CreateGeometryFromWkt(f"LINESTRING ({middle} {TOP - side - 500}, {middle} {TOP + 500})")
    )
    layer.CreateFeature(feature)
    roads.Close()
    wide = (CELLS + 20, cells.shape[1] + 20)
    raster(folder / "landcover.tif", cells, gdal.GDT_Byte)
    raster(folder / "elevation.tif", np.full(wide, 100.0), gdal.GDT_Float32, margin=10)
    raster(folder / "resource.tif", np.full(wide, 7.5), gdal.GDT_Float32, margin=10)
    params = {"technology": "onshore_wind", "region_field": "name"}
    (folder / "params.json").write_text(json.dumps(params))


if __name__ == "__main__":
    main(Path(sys.argv[1]))
