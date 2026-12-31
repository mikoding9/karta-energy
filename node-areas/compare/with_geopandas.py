# SPDX-License-Identifier: MIT
# /// script
# requires-python = ">=3.12"
# dependencies = ["geopandas==1.2.1", "shapely==2.2.0"]
# [tool.uv]
# exclude-newer = "2026-12-31T00:00:00Z"
# ///
"""Compares the tool's areas with those of GeoPandas, which PyPSA-Eur and PyPSA-Earth use.

uv run with_geopandas.py PLACES

PLACES has the folders that places.py made, each with the tool's result.gpkg. Drawn on the same
plane, the areas must be the same. Drawn in degrees, as both models do, they are not: the table
says by how much.
"""

import sys
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd

PLANE = 3035
MOST = 1e-5
"""Of an area: how far two ways of drawing the same may be apart."""


def draw(nodes: gpd.GeoDataFrame, land: gpd.GeoDataFrame, system: int) -> gpd.GeoSeries:
    """The areas for each country on its own, drawn in ``system``, given on the plane."""
    drawn = []
    for shape in land.geometry:
        members = nodes[nodes.within(shape)].to_crs(system)
        # A straight line of the plane is a curve in degrees: points every 5 km keep it.
        outline = gpd.GeoSeries([shape.segmentize(5000)], crs=PLANE).to_crs(system)
        cells = members.voronoi_polygons(extend_to=outline.iloc[0])
        cells = gpd.GeoDataFrame(geometry=cells, crs=system)
        cells = cells.sjoin(members[["name", "geometry"]], predicate="contains")
        parts = cells.set_index("name").geometry.intersection(outline.iloc[0])
        longest = 0.02 if system == 4326 else 5000
        drawn.append(parts.segmentize(longest).to_crs(PLANE))
    return pd.concat(drawn)


def main(places: Path) -> None:
    print(
        "| Place | Areas | Most apart, on the same plane | In degrees: land at another node |",
        end="",
    )
    print(" Half of the areas are off by more than | Most |")
    print("|---|--:|--:|--:|--:|--:|")
    wrong = []
    for place in sorted(path.parent for path in places.glob("*/result.gpkg")):
        nodes = gpd.read_file(place / "nodes.gpkg").to_crs(PLANE)
        land = gpd.read_file(place / "boundaries.gpkg").to_crs(PLANE)
        ours = gpd.read_file(place / "result.gpkg").set_index("name").to_crs(PLANE)
        same = draw(nodes, land, PLANE).reindex(ours.index)
        apart = ours.geometry.symmetric_difference(same).area / ours.area
        reported = (ours["node_area_km2"] * 1e6 / same.area - 1).abs()
        worst = max(apart.max(), reported.max())
        if len(ours) != len(nodes) or not worst < MOST:
            wrong.append(f"{place.name}: {len(ours)} of {len(nodes)} areas, {worst:.1e} apart")
        degrees = draw(nodes, land, 4326).reindex(ours.index)
        elsewhere = 1 - ours.geometry.intersection(degrees).area.sum() / ours.area.sum()
        off = (degrees.area / ours.area - 1).abs()
        print(
            f"| {place.name} | {len(ours)} | {worst:.0e} | {elsewhere:.1%} |"
            f" {np.median(off):.1%} | {off.max():.0%} |"
        )
    if wrong:
        sys.exit("Not the same areas:\n" + "\n".join(wrong))
    if not list(places.glob("*/result.gpkg")):
        sys.exit("There is nothing to compare.")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
