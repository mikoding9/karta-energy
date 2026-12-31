# SPDX-License-Identifier: MIT
"""Makes made-up nodes and land for the comparison with GeoPandas. Runs in the tools' image.

python3 places.py FOLDER

Each place has two countries that share a border, with a wavy coast. Nothing in it is real.
"""

import json
import math
import sys
from pathlib import Path

import numpy as np
from osgeo import gdal, ogr, osr

# The middle, the radius in km, and how many nodes.
PLACES = {
    "belgium-size": (4.5, 50.5, 120, 60),
    "france-size": (2.5, 46.5, 450, 400),
    "nordic-size": (18.0, 64.0, 600, 400),
}


def write(path: Path, system: osr.SpatialReference, shapes: dict[str, ogr.Geometry]) -> None:
    target = gdal.GetDriverByName("GPKG").Create(str(path), 0, 0, 0)
    layer = target.CreateLayer(path.stem, system, ogr.wkbUnknown)
    layer.CreateField(ogr.FieldDefn("name", ogr.OFTString))
    layer.StartTransaction()
    for name, shape in shapes.items():
        feature = ogr.Feature(layer.GetLayerDefn())
        feature["name"] = name
        feature.SetGeometry(shape)
        layer.CreateFeature(feature)
    layer.CommitTransaction()
    target.Close()


def polygon(points: np.ndarray) -> ogr.Geometry:
    ring = ogr.Geometry(ogr.wkbLinearRing)
    for x, y in points:
        ring.AddPoint_2D(x, y)
    ring.CloseRings()
    shape = ogr.Geometry(ogr.wkbPolygon)
    shape.AddGeometry(ring)
    return shape


def main(folder: Path) -> None:
    gdal.UseExceptions()
    ogr.UseExceptions()
    system = osr.SpatialReference()
    system.ImportFromEPSG(3035)
    system.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    degrees = system.CloneGeogCS()
    degrees.ImportFromEPSG(4326)
    degrees.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    there = osr.CoordinateTransformation(degrees, system)
    random = np.random.default_rng(20261231)
    for name, (lon, lat, radius, count) in PLACES.items():
        place = folder / name
        place.mkdir(parents=True)
        x, y, _ = there.TransformPoint(lon, lat)
        angle = np.linspace(-math.pi / 2, math.pi / 2, 400)
        coast = radius * 1000 * (1 + 0.1 * np.sin(5 * angle) + 0.02 * np.sin(60 * angle))
        east = np.column_stack([x + coast * np.cos(angle), y + coast * np.sin(angle)])
        west = east * (-1, 1) + (2 * x, 0)
        write(place / "boundaries.gpkg", system, {"west": polygon(west), "east": polygon(east)})
        spread = 0.85 * radius * 1000 * np.sqrt(random.random(count))
        around = 2 * math.pi * random.random(count)
        nodes = {}
        for number, (away, to) in enumerate(zip(spread, around, strict=True)):
            point = ogr.Geometry(ogr.wkbPoint)
            point.AddPoint_2D(x + away * math.cos(to), y + away * math.sin(to))
            nodes[f"node {number}"] = point
        write(place / "nodes.gpkg", system, nodes)
        (place / "params.json").write_text(json.dumps({"node_field": "name"}))


if __name__ == "__main__":
    main(Path(sys.argv[1]))
