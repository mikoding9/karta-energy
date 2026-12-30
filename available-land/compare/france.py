# SPDX-License-Identifier: MIT
"""The public France map of wind and solar, with an old and a new version of the tool.

Runs in the tool's image, for its GDAL:

python3 france.py regions FOLDER BORDERS
python3 france.py landcover FOLDER LANDCOVER
python3 france.py excluded_areas FOLDER
python3 france.py compare FOLDER

A saved recipe must keep its numbers. So "compare" fails unless the new version gives every
department exactly what the old one gave. The totals of the public map are printed beside them.
They can differ a little, because Natura 2000 is read from a live service.

Data, none of it kept in the repository:
- Borders: Natural Earth 1:10m, states and provinces. Public domain.
- Land cover: Copernicus Global Land Cover 2019, https://doi.org/10.5281/zenodo.3939050. CC BY 4.0.
- Natura 2000: MNHN (INPN), from https://data.geopf.fr/wfs. Licence Ouverte.
"""

import json
import sqlite3
import sys
import time
import urllib.parse
import urllib.request
from collections.abc import Iterator
from pathlib import Path

from osgeo import gdal, ogr, osr

for module in (gdal, ogr, osr):
    module.UseExceptions()

PUBLIC = {"onshore_wind": 140_409, "solar": 279_639}
"""Of the map at https://demo.kartacms.com/m/room-for-wind-and-solar, in km2."""
DEPARTMENTS = 96
WFS = "https://data.geopf.fr/wfs"
LAYERS = ("patrinat_sic:sic", "patrinat_zps:zps")
FIELDS = ("area_km2", "available_km2", "available_pct", "unknown_pct", "p_nom_max_mw", "mw_per_km2")


def regions(folder: Path, borders: str) -> None:
    # Two names are misspelt in the source.
    query = (
        "SELECT CASE name WHEN 'Seien-et-Marne' THEN 'Seine-et-Marne'"
        " WHEN 'Haute-Rhin' THEN 'Haut-Rhin' ELSE name END AS name, geometry"
        " FROM ne_10m_admin_1_states_provinces"
        " WHERE adm0_a3 = 'FRA' AND type_en = 'Metropolitan department'"
    )
    gdal.VectorTranslate(
        str(folder / "regions.gpkg"),
        gdal.OpenEx(borders, gdal.OF_VECTOR),
        format="GPKG",
        SQLStatement=query,
        SQLDialect="SQLite",
        layerName="regions",
        geometryType="PROMOTE_TO_MULTI",
    ).Close()


def landcover(folder: Path, source: str) -> None:
    gdal.SetConfigOption("GDAL_DISABLE_READDIR_ON_OPEN", "EMPTY_DIR")
    gdal.SetConfigOption("GDAL_HTTP_MAX_RETRY", "5")
    options = ["COMPRESS=DEFLATE", "TILED=YES"]
    window = [-5.5, 51.4, 9.9, 41.1]
    gdal.Translate(
        str(folder / "landcover.tif"), source, projWin=window, creationOptions=options
    ).Close()


def pages(layer: str, key: str, size: int, wanted: str = "", fields: str = "") -> Iterator[dict]:
    """Every feature once, sorted by its key: a field that must be unique, or some get lost."""
    seen: set[str] = set()
    total = None
    while total is None or len(seen) < total:
        query = {
            "SERVICE": "WFS",
            "VERSION": "2.0.0",
            "REQUEST": "GetFeature",
            "TYPENAMES": layer,
            "SRSNAME": "EPSG:2154",
            "OUTPUTFORMAT": "application/json",
            "SORTBY": key,
            "COUNT": size,
            "STARTINDEX": len(seen),
        }
        if wanted:
            query["CQL_FILTER"] = wanted
        if fields:
            query["PROPERTYNAME"] = fields
        for wait in (5, 20, None):
            try:
                address = f"{WFS}?{urllib.parse.urlencode(query)}"
                with urllib.request.urlopen(address, timeout=120) as answer:  # noqa: S310
                    page = json.load(answer)
                break
            except (OSError, ValueError):
                if wait is None:
                    raise
                time.sleep(wait)
        total = page["numberMatched"]
        if not page["features"]:
            break
        for feature in page["features"]:
            name = feature["properties"][key]
            if name in seen:
                sys.exit(f"{layer} has {name} twice.")
            seen.add(name)
            yield feature
    if len(seen) != total:
        sys.exit(f"{layer} has {total} features, but {len(seen)} came.")
    print(f"{layer}: {total} features", flush=True)


def excluded_areas(folder: Path) -> None:
    system = osr.SpatialReference()
    system.ImportFromEPSG(2154)
    system.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    path = str(folder / "excluded_areas.gpkg")
    target = gdal.GetDriverByName("GPKG").Create(path, 0, 0, 0, gdal.GDT_Unknown)
    layer = target.CreateLayer("natura_2000", system, ogr.wkbMultiPolygon)
    layer.StartTransaction()
    for name in LAYERS:
        # Not by the other id: it isn't unique.
        for site in pages(name, "id_mnhn", 100):
            shape = ogr.CreateGeometryFromJson(json.dumps(site["geometry"]))
            shape.FlattenTo2D()
            if not shape.IsValid():
                shape = shape.MakeValid(["METHOD=STRUCTURE", "KEEP_COLLAPSED=NO"])
            feature = ogr.Feature(layer.GetLayerDefn())
            feature.SetGeometry(ogr.ForceToMultiPolygon(shape))
            layer.CreateFeature(feature)
    layer.CommitTransaction()
    target.Close()


def _numbers(path: Path) -> dict[str, tuple]:
    with sqlite3.connect(path) as database:
        rows = database.execute(
            f"SELECT name, {', '.join(FIELDS)} FROM available_land"  # noqa: S608
        ).fetchall()
    return {row[0]: row[1:] for row in rows}


def compare(folder: Path) -> None:
    wrong = 0
    print("| | Old version, km2 | New version, km2 | Departments that differ | Public map, km2 |")
    print("|---|--:|--:|--:|--:|")
    for technology, public in PUBLIC.items():
        old = _numbers(folder / f"{technology}.old.gpkg")
        new = _numbers(folder / f"{technology}.new.gpkg")
        if len(old) != DEPARTMENTS or old.keys() != new.keys():
            sys.exit(f"There are {len(old)} and {len(new)} departments, not {DEPARTMENTS}.")
        differ = sum(old[name] != new[name] for name in old)
        wrong += differ
        place = FIELDS.index("available_km2")
        sums = [sum(row[place] for row in rows.values()) for rows in (old, new)]
        print(f"| {technology} | {sums[0]:,.2f} | {sums[1]:,.2f} | {differ} | {public:,} |")
    if wrong:
        sys.exit("\nThe new version changes the numbers of saved recipes.")


if __name__ == "__main__":
    what, where, *sources = sys.argv[1:]
    steps = {f.__name__: f for f in (regions, landcover, excluded_areas, compare)}
    steps[what](Path(where), *sources)
