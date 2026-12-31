# SPDX-License-Identifier: MIT
"""Adds two nodes to the regions of available-land's example. Runs in the tools' image.

python3 place.py FOLDER

FOLDER is what ../../available-land/example/place.py made: three squares of 10 by 10 km in a
row. The nodes are in the middle of the first two. So with areas that cross the squares, the
first has 100 km2, and the second the other 200.

Karta keeps layers in WGS 84, where a straight line of the plane is a curve. So the squares get
a point every 500 m here. With their corners alone the first area would have 99.992 km2.
"""

import sys
from pathlib import Path

from osgeo import gdal, ogr, osr

NODES = {"west": 5_205_000, "east": 5_215_000}


def main(folder: Path) -> None:
    gdal.UseExceptions()
    ogr.UseExceptions()
    system = osr.SpatialReference()
    system.ImportFromEPSG(3035)
    system.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    target = gdal.GetDriverByName("GPKG").Create(str(folder / "nodes.gpkg"), 0, 0, 0)
    layer = target.CreateLayer("nodes", system, ogr.wkbPoint)
    layer.CreateField(ogr.FieldDefn("name", ogr.OFTString))
    for name, x in NODES.items():
        feature = ogr.Feature(layer.GetLayerDefn())
        feature["name"] = name
        feature.SetGeometryDirectly(ogr.CreateGeometryFromWkt(f"POINT ({x} 3995000)"))
        layer.CreateFeature(feature)
    target.Close()
    gdal.VectorTranslate(
        str(folder / "boundaries.gpkg"), str(folder / "regions.gpkg"), segmentizeMaxDist=500
    )


if __name__ == "__main__":
    main(Path(sys.argv[1]))
