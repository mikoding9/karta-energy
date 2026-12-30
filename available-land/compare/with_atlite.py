# SPDX-License-Identifier: MIT
# /// script
# requires-python = ">=3.11"
# dependencies = ["atlite==0.8.0", "geopandas", "pyproj", "rasterio", "shapely>=2"]
#
# [tool.uv]
# exclude-newer = "2026-12-30T00:00:00Z"
# ///
"""Compares results of the tool with atlite, the library PyPSA uses for the same step.

uv run with_atlite.py FOLDER [--strict]

Each folder in FOLDER is a place that places.py made, with the tool's results in it. atlite
counts the same land four times, each time one step closer to how the tool does it, so that
every difference has a cause. The last step must give the tool's number to the cell; with
--strict, the script fails if it doesn't.
"""

import json
import sys
from pathlib import Path

import geopandas as gpd
import numpy as np
import rasterio
from atlite.gis import ExclusionContainer, shape_availability
from pyproj import Transformer
from rasterio.features import geometry_mask
from rasterio.transform import from_origin
from shapely.geometry import box

CELL = 100
LAYERS = ("nature", "water", "roads", "excluded_areas")
STEPS = ("as PyPSA", "circles", "towns outside", "exact")


def on_plane(path: Path, crs: str) -> gpd.GeoDataFrame:
    """With points every 0.05 degrees or 5 km, as the tool adds them."""
    shapes = gpd.read_file(path)
    piece = 0.05 if shapes.crs.is_geographic else 5000
    shapes["geometry"] = shapes.geometry.force_2d().segmentize(piece)
    return shapes.to_crs(crs)


def exact_landcover(source: Path, target: Path, crs: str, bounds: tuple) -> None:
    """The land cover on the grid: each cell has the value at its centre, calculated here."""
    west, south, east, north = bounds
    columns, rows = round((east - west) / CELL), round((north - south) / CELL)
    x = west + (np.arange(columns) + 0.5) * CELL
    grid = np.full((rows, columns), 255, dtype=np.uint8)
    with rasterio.open(source) as raster:
        values, to_place = raster.read(1), ~raster.transform
        to_raster = Transformer.from_crs(crs, raster.crs, always_xy=True)
    for row in range(rows):
        y = np.full(columns, north - (row + 0.5) * CELL)
        column_at, row_at = to_place * to_raster.transform(x, y)
        column_at, row_at = np.floor(column_at).astype(int), np.floor(row_at).astype(int)
        inside = (column_at >= 0) & (column_at < values.shape[1])
        inside &= (row_at >= 0) & (row_at < values.shape[0])
        grid[row, inside] = values[row_at[inside], column_at[inside]]
    profile = {"driver": "GTiff", "count": 1, "dtype": "uint8", "nodata": 255, "crs": crs}
    profile |= {"transform": from_origin(west, north, CELL, CELL), "compress": "deflate"}
    with rasterio.open(target, "w", width=columns, height=rows, **profile) as out:
        out.write(grid, 1)


def excluder(place: Path, used: dict, crs: str, raster: Path, step: str) -> ExclusionContainer:
    container = ExclusionContainer(crs=crs, res=CELL)
    container.add_raster(raster, codes=used["classes"], invert=True)
    if used["settlement_distance_m"] > 0:
        container.add_raster(
            raster,
            codes=used["settlement_classes"],
            buffer=used["settlement_distance_m"],
            buffer_geometry="diamond" if step == "as PyPSA" else "circular",
        )
    for name in LAYERS:
        if not used[name]:
            continue
        shapes, distance = on_plane(place / f"{name}.gpkg", crs), used[f"{name}_distance_m"]
        if step == "exact" and distance > 0:
            # Arcs of as many pieces as the tool's. atlite's have about half.
            shapes["geometry"] = shapes.buffer(distance + 0.001, quad_segs=30)
            distance = 0
        container.add_geometry(shapes, buffer=distance)
    return container


def count(shape: gpd.GeoSeries, container: ExclusionContainer, margin: float) -> int:
    """Available cells in one region. With a margin, atlite sees the land around it too."""
    if margin == 0:
        return int(shape_availability(shape, container)[0].sum())
    west, south, east, north = shape.total_bounds
    around = box(west - margin, south - margin, east + margin, north + margin)
    wide = gpd.GeoSeries([around.segmentize(1000)], crs=shape.crs)
    free, transform = shape_availability(wide, container)
    return int((free & geometry_mask(shape, free.shape, transform, invert=True)).sum())


def compare(place: Path, technology: str) -> list[dict]:
    used = json.loads((place / f"{technology}.used.json").read_text())["used"]
    if used["cell_m"] != CELL:
        raise ValueError(f"cells of {used['cell_m']} m, not {CELL}")
    crs = used["crs"]
    regions = on_plane(place / "regions.gpkg", crs)
    results = gpd.read_file(place / f"{technology}.gpkg").set_index("name")
    margin = used["settlement_distance_m"] + 5 * CELL
    west, south, east, north = regions.total_bounds
    bounds = (
        *(np.floor((np.array([west, south]) - 2 * margin) / CELL) * CELL),
        *(np.ceil((np.array([east, north]) + 2 * margin) / CELL) * CELL),
    )
    exact = place / "exact.tif"
    exact_landcover(place / "landcover.tif", exact, crs, bounds)
    rows = []
    for index, name in regions["name"].items():
        shape = regions.geometry.loc[[index]]
        tool = round(results.loc[name, "available_km2"] * 1e6 / CELL**2)
        row = {"place": place.name, "region": name, "technology": technology, "tool": tool}
        for step in STEPS:
            raster = exact if step == "exact" else place / "landcover.tif"
            container = excluder(place, used, crs, raster, step)
            wide = margin if step in ("towns outside", "exact") else 0
            row[step] = count(shape, container, wide)
        rows.append(row)
        print(row, file=sys.stderr, flush=True)
    return rows


def main() -> int:
    folder, strict = Path(sys.argv[1]), "--strict" in sys.argv[2:]
    rows = []
    for place in sorted(p for p in folder.iterdir() if p.is_dir()):
        for params in sorted(place.glob("*.params.json")):
            rows += compare(place, params.name.removesuffix(".params.json"))
    print("atlite against the tool. The last column is in cells of 0.01 km2.\n")
    print("| Place | Technology | Tool, km2 | As PyPSA | Circles | Towns outside | Exact |")
    print("|---|---|--:|--:|--:|--:|--:|")
    for row in rows:
        where = row["place"] + ("" if row["region"] == row["place"] else f" {row['region']}")
        shares = [f"{100 * (row[step] / row['tool'] - 1):+.3f} %" for step in STEPS[:-1]]
        off = f"{row['exact'] - row['tool']:+d}"
        cells = [where, row["technology"], f"{row['tool'] / 100:,.2f}", *shares, off]
        print(f"| {' | '.join(cells)} |")
    wrong = [row for row in rows if row["exact"] != row["tool"]]
    if wrong and strict:
        print(f"\n{len(wrong)} of {len(rows)} differ in the last step.")
    return 1 if strict and (wrong or not rows) else 0


if __name__ == "__main__":
    sys.exit(main())
