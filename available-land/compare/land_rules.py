# SPDX-License-Identifier: MIT
"""Makes the places that compare the rules for land on real data. Runs in the tool's image.

python3 land_rules.py FOLDER BORDERS LANDCOVER HEIGHTS

The place is Hautes-Alpes in France: steep mountains, a large lake, roads in the valleys and
much protected nature. Each rule is there alone, and then all together. The distances and the
slope only exercise the rules. They are not a recommendation.

HEIGHTS is the address of the bucket of the Copernicus DEM. Data, none of it kept in the
repository:
- Border: Natural Earth 1:10m. Public domain.
- Land cover: Copernicus Global Land Cover 2019, https://doi.org/10.5281/zenodo.3939050. CC BY 4.0.
- Nature: Natura 2000, MNHN (INPN), from https://data.geopf.fr/wfs. Licence Ouverte.
- Water and roads: BD TOPO, IGN, from https://data.geopf.fr/wfs. Licence Ouverte.
- Heights: produced using Copernicus WorldDEM-90 (c) DLR e.V. 2010-2014 and (c) Airbus Defence and
  Space GmbH 2014-2018 provided under COPERNICUS by the European Union and ESA; all rights reserved.
"""

import json
import math
import os
import sys
from pathlib import Path

from france import pages
from osgeo import gdal, ogr
from places import MARGIN, system, write_params, write_shapes

NAME = "Hautes-Alpes"
RULES = {
    "nature": {"nature_distance_m": 500},
    "water": {"water_distance_m": 100},
    "roads": {"roads_distance_m": 200},
    "slope": {"max_slope_pct": 20},
}
FILES = {"slope": "elevation.tif"}
NEAR = 0.02
"""Degrees around the region in which shapes are read: more than the longest distance."""


def region(borders: str) -> ogr.Geometry:
    source = gdal.OpenEx(borders, gdal.OF_VECTOR)
    for feature in source.GetLayer(0):
        if feature["adm0_a3"] == "FRA" and feature["name"] == NAME:
            return feature.GetGeometryRef().Clone()
    sys.exit(f"{NAME} isn't among the borders.")


def shapes(path: Path, layers: dict[str, tuple[str, str, str, str]], box: str) -> None:
    """All shapes of a few layers that touch the box, as they come: the tool must repair them."""
    target = gdal.GetDriverByName("GPKG").Create(str(path), 0, 0, 0, gdal.GDT_Unknown)
    layer = target.CreateLayer(path.stem, system(2154), ogr.wkbUnknown)
    layer.StartTransaction()
    broken = 0
    for name, (key, geometry, more, fields) in layers.items():
        wanted = f"BBOX({geometry},{box},'EPSG:4326'){more}"
        for found in pages(name, key, 1000 if key == "cleabs" else 100, wanted, fields):
            about = found["properties"]
            # A tunnel is in no one's way. A made-up road only joins others in the data.
            if about.get("fictif") or str(about.get("position_par_rapport_au_sol")).startswith("-"):
                continue
            shape = ogr.CreateGeometryFromJson(json.dumps(found["geometry"]))
            broken += not shape.IsValid()
            feature = ogr.Feature(layer.GetLayerDefn())
            feature.SetGeometryDirectly(shape)
            layer.CreateFeature(feature)
    layer.CommitTransaction()
    print(f"{path.stem}: {layer.GetFeatureCount()} shapes, {broken} of them broken", flush=True)
    target.Close()


def cut(source: gdal.Dataset, path: Path, box: tuple[float, ...]) -> None:
    west, east, south, north = box
    options = ["COMPRESS=DEFLATE", "TILED=YES"]
    window = [west - MARGIN, north + MARGIN, east + MARGIN, south - MARGIN]
    gdal.Translate(str(path), source, projWin=window, creationOptions=options).Close()


def main(folder: Path, borders: str, landcover: str, heights: str) -> None:
    gdal.SetConfigOption("GDAL_DISABLE_READDIR_ON_OPEN", "EMPTY_DIR")
    gdal.SetConfigOption("GDAL_HTTP_MAX_RETRY", "5")
    gdal.SetConfigOption("GDAL_HTTP_RETRY_DELAY", "5")
    shape = region(borders)
    west, east, south, north = shape.GetEnvelope()
    data = folder.parent / f"{folder.name}-data"
    data.mkdir(parents=True)
    cut(gdal.Open(landcover), data / "landcover.tif", (west, east, south, north))
    tiles = []
    for lat in range(math.floor(south - MARGIN), math.floor(north + MARGIN) + 1):
        for lon in range(math.floor(west - MARGIN), math.floor(east + MARGIN) + 1):
            tile = f"Copernicus_DSM_COG_30_N{lat:02}_00_E{lon:03}_00_DEM"
            tiles.append(f"/vsicurl/{heights}/{tile}/{tile}.tif")
    cut(gdal.BuildVRT("", tiles), data / "elevation.tif", (west, east, south, north))
    box = f"{west - NEAR},{south - NEAR},{east + NEAR},{north + NEAR}"
    nature = ("id_mnhn", "geom", "", "id_mnhn,geom")
    shapes(data / "nature.gpkg", {"patrinat_sic:sic": nature, "patrinat_zps:zps": nature}, box)
    water = ("cleabs", "geometrie", "", "cleabs,geometrie")
    shapes(data / "water.gpkg", {"BDTOPO_V3:surface_hydrographique": water}, box)
    roads = (
        "cleabs",
        "geometrie",
        " AND importance IN ('1','2','3','4')",
        "cleabs,geometrie,fictif,position_par_rapport_au_sol",
    )
    shapes(data / "roads.gpkg", {"BDTOPO_V3:troncon_de_route": roads}, box)

    for case, rules in {"no rule": [], **{rule: [rule] for rule in RULES}, "all": [*RULES]}.items():
        place = folder / case.replace(" ", "-")
        place.mkdir(parents=True)
        write_shapes(place / "regions.gpkg", {place.name: shape}, 4326)
        os.link(data / "landcover.tif", place / "landcover.tif")
        settings: dict[str, object] = {}
        for rule in rules:
            file = FILES.get(rule, f"{rule}.gpkg")
            os.link(data / file, place / file)
            settings |= RULES[rule]
        write_params(place, **settings)


if __name__ == "__main__":
    main(Path(sys.argv[1]), *sys.argv[2:])
