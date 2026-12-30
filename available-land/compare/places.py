# SPDX-License-Identifier: MIT
"""Makes the places for the comparison with atlite. Runs in the tool's image, for its GDAL.

python3 places.py made-up FOLDER
python3 places.py real FOLDER LANDCOVER BORDERS COUNTRY

Only the second reads real data: the Copernicus Global Land Cover map of 2019 (CC BY 4.0,
https://doi.org/10.5281/zenodo.3939050; read piece by piece, never whole) and the borders of
Natural Earth (public domain, 1:10m). Neither is kept in the repository.
"""

import json
import math
import sys
from pathlib import Path

import numpy as np
from osgeo import gdal, ogr, osr

for module in (gdal, ogr, osr):
    module.UseExceptions()

COUNTRIES = {
    "NLD": ("netherlands", "EPSG:3035"),
    "CHE": ("switzerland", "EPSG:3035"),
    "GRC": ("greece", "EPSG:3035"),
    "KEN": ("kenya", "auto"),
}
EUROPE = (-12.0, 35.0, 34.0, 72.0)
"""West, east, south, north. The Netherlands have islands in the Caribbean too, which
EPSG:3035 can't show."""
MARGIN = 0.1
"""Degrees around a country: more than the distance to settlement."""


def system(code: int) -> osr.SpatialReference:
    found = osr.SpatialReference()
    found.ImportFromEPSG(code)
    found.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    return found


def write_shapes(path: Path, shapes: dict[str, ogr.Geometry], code: int) -> None:
    target = gdal.GetDriverByName("GPKG").Create(str(path), 0, 0, 0, gdal.GDT_Unknown)
    layer = target.CreateLayer(path.stem, system(code), ogr.wkbUnknown)
    layer.CreateField(ogr.FieldDefn("name", ogr.OFTString))
    for name, shape in shapes.items():
        feature = ogr.Feature(layer.GetLayerDefn())
        feature["name"] = name
        feature.SetGeometry(shape)
        layer.CreateFeature(feature)
    target.Close()


def write_params(folder: Path, **params: object) -> None:
    for technology in ("onshore_wind", "solar"):
        text = json.dumps({"technology": technology, "region_field": "name", **params})
        (folder / f"{technology}.params.json").write_text(text)


# --- Made up ------------------------------------------------------------------------------

LEFT, TOP, SIDE = 5_200_000, 4_100_000, 1000
"""A square of 100 km in Estonia, on Europe's grid, in cells of 100 m."""


def blob(rng: np.random.Generator, radius: float) -> ogr.Geometry:
    """An uneven shape of 40 corners, in metres on the grid."""
    middle = rng.uniform(0.15, 0.85, 2) * SIDE * 100 + (LEFT, TOP - SIDE * 100)
    ring = ogr.Geometry(ogr.wkbLinearRing)
    away = radius * rng.uniform(0.6, 1.3, 40)
    for step in range(41):
        angle = 2 * math.pi * step / 40
        ring.AddPoint_2D(
            middle[0] + away[step % 40] * math.cos(angle),
            middle[1] + away[step % 40] * math.sin(angle),
        )
    shape = ogr.Geometry(ogr.wkbPolygon)
    shape.AddGeometry(ring)
    return shape


def path_of(rng: np.random.Generator) -> ogr.Geometry:
    line = ogr.Geometry(ogr.wkbLineString)
    x, y = rng.uniform((LEFT, TOP - SIDE * 100), (LEFT + SIDE * 100, TOP))
    for dx, dy in rng.normal(0, 3000, (12, 2)):
        line.AddPoint_2D(x, y)
        x, y = x + dx, y + dy
    return line


def made_up(folder: Path) -> None:
    """Once with the land cover on the tool's own grid, and once in longitude and latitude."""
    rng = np.random.default_rng(20261230)
    patches = rng.choice(
        [20, 40, 80, 115, 0], (SIDE // 8, SIDE // 8), p=[0.2, 0.5, 0.1, 0.18, 0.02]
    )
    cells = np.kron(patches, np.ones((8, 8), dtype=np.uint8)).astype(np.uint8)
    for row, column in rng.integers(0, SIDE - 12, (120, 2)):
        height, width = rng.integers(1, 12, 2)
        cells[row : row + height, column : column + width] = 50
    # Hills of a few km, about as steep as the limit, and rough ground.
    x, y = np.meshgrid(np.arange(SIDE) / 10, np.arange(SIDE) / 10)
    heights = 500 + 200 * np.sin(x / 0.9) * np.cos(y / 1.1) + rng.normal(0, 5, (SIDE, SIDE))
    layers = {
        "regions": {name: blob(rng, 25_000) for name in "ABC"},
        "nature": {str(i): blob(rng, 3000) for i in range(12)},
        "water": {str(i): path_of(rng) for i in range(8)},
        "roads": {str(i): path_of(rng) for i in range(20)},
    }
    for name in ("made-up-metres", "made-up-degrees"):
        place = folder / name
        place.mkdir(parents=True)
        # In degrees with the pixels of the Copernicus maps of land cover and of heights.
        for what, values, kind, none, pixel in (
            ("landcover", cells, gdal.GDT_Byte, 255, 1 / 1008),
            ("elevation", heights, gdal.GDT_Float32, -9999, 1 / 1200),
        ):
            path = str(place / f"{what}.tif")
            raster = gdal.GetDriverByName("MEM").Create("", SIDE, SIDE, 1, kind)
            raster.SetGeoTransform((LEFT, 100, 0, TOP, 0, -100))
            raster.SetSpatialRef(system(3035))
            raster.GetRasterBand(1).SetNoDataValue(none)
            raster.GetRasterBand(1).WriteArray(values)
            if name.endswith("metres"):
                gdal.Translate(path, raster).Close()
            else:
                gdal.Warp(path, raster, dstSRS="EPSG:4326", xRes=pixel, yRes=pixel).Close()
        for layer, shapes in layers.items():
            write_shapes(place / f"{layer}.gpkg", shapes, 3035)
        write_params(
            place,
            nature_distance_m=450,
            water_distance_m=120,
            roads_distance_m=230,
            max_slope_pct=20,
        )


# --- Real ---------------------------------------------------------------------------------


def real(folder: Path, landcover: str, borders: str, country: str) -> None:
    gdal.SetConfigOption("GDAL_DISABLE_READDIR_ON_OPEN", "EMPTY_DIR")
    gdal.SetConfigOption("GDAL_HTTP_MAX_RETRY", "5")
    gdal.SetConfigOption("GDAL_HTTP_RETRY_DELAY", "5")
    name, crs = COUNTRIES[country]
    world = gdal.Open(landcover)
    left, width, _, top, _, height = world.GetGeoTransform()
    countries = gdal.OpenEx(borders, gdal.OF_VECTOR)
    for feature in countries.GetLayer(0):
        if feature["ADM0_A3"] != country:
            continue
        shape = ogr.Geometry(ogr.wkbMultiPolygon)
        for part in ogr.ForceToMultiPolygon(feature.GetGeometryRef().Clone()):
            west, east, south, north = part.GetEnvelope()
            inside = west > EUROPE[0] and east < EUROPE[1] and south > EUROPE[2]
            if crs == "auto" or inside:
                shape.AddGeometry(part)
        place = folder / name
        place.mkdir(parents=True)
        write_shapes(place / "regions.gpkg", {name: shape}, 4326)
        write_params(place, crs=crs)
        west, east, south, north = shape.GetEnvelope()
        # Whole cells of the map, so that none is moved.
        first = math.floor((west - MARGIN - left) / width)
        last = math.ceil((east + MARGIN - left) / width)
        upper = math.floor((north + MARGIN - top) / height)
        lower = math.ceil((south - MARGIN - top) / height)
        window = [first, upper, last - first, lower - upper]
        options = ["COMPRESS=DEFLATE", "TILED=YES"]
        gdal.Translate(
            str(place / "landcover.tif"), world, srcWin=window, creationOptions=options
        ).Close()
        print(f"{name}: {window[2]} by {window[3]} cells of the map", flush=True)
        return
    sys.exit(f"{country} isn't among the borders.")


if __name__ == "__main__":
    kind, where, *sources = sys.argv[1:]
    {"made-up": made_up, "real": real}[kind](Path(where), *sources)
