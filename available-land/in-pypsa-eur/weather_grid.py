# SPDX-License-Identifier: MIT
"""Rebuilds the limits of PyPSA-Eur, to show where they differ from a count of cells.

python3 weather_grid.py PYPSA_EUR FOLDER

PyPSA-Eur doesn't add up the free cells of a region. It averages them onto the cells of the
weather data, of about 25 km, and multiplies each share by the area of that cell. This script does
both with atlite, on the same free cells. Runs with PyPSA-Eur's own Python.
"""

import sys
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio
import yaml
from atlite.gis import ExclusionContainer, shape_availability, shape_availability_reprojected
from shapely.geometry import box

STEP = 0.25
"""Degrees, of ERA5. The place of the grid is that of PyPSA-Eur's test, in its settings."""
CARRIERS = ("onwind", "solar", "solar-hsat")


def main(model: Path, folder: Path) -> int:
    renewable = yaml.safe_load((model / "config/config.default.yaml").read_text())["renewable"]
    test = yaml.safe_load((model / "config/test/config.electricity.yaml").read_text())["atlite"]
    cutout = test["cutouts"][test["default_cutout"]]
    west, east, south, north = *cutout["x"], *cutout["y"]
    xs, ys = np.arange(west, east + STEP / 2, STEP), np.arange(north, south - STEP / 2, -STEP)
    grid = rasterio.Affine(STEP, 0, west - STEP / 2, 0, -STEP, north + STEP / 2)
    half = STEP / 2
    cells = [box(x - half, y - half, x + half, y + half) for y in ys for x in xs]
    area = gpd.GeoSeries(cells, crs=4326).to_crs(3035).area.to_numpy() / 1e6
    area = area.reshape(len(ys), len(xs))

    [corine] = (model / "data").glob("corine/**/corine.tif")
    [natura] = (model / "data").glob("natura/**/natura.tiff")
    regions = gpd.read_file(model / "resources/test-elec/onshore_regions.geojson")
    regions = regions.set_index("name").geometry.to_crs(3035)
    theirs = pd.read_csv(folder / "theirs.csv").set_index(["carrier", "bus"])["p_nom_max"]
    print("| Region | Carrier | Cells, MW | Over the weather grid, MW | Change | PyPSA-Eur, MW |")
    print("|---|---|--:|--:|--:|--:|")
    off = 0.0
    for carrier in CARRIERS:
        settings = renewable[carrier]
        codes = settings["corine"]
        codes = {"grid_codes": codes} if isinstance(codes, list) else codes
        excluder = ExclusionContainer(crs=3035, res=100)
        excluder.add_raster(natura, nodata=0, allow_no_overlap=True)
        excluder.add_raster(corine, codes=codes["grid_codes"], invert=True, crs=3035)
        if codes.get("distance", 0) > 0:
            near = codes["distance_grid_codes"]
            excluder.add_raster(corine, codes=near, buffer=codes["distance"], crs=3035)
        density = settings["capacity_per_sqkm"]
        for name in regions.index:
            shape = regions.loc[[name]]
            counted = shape_availability(shape, excluder)[0].sum() * 0.01 * density
            share, _ = shape_availability_reprojected(shape, excluder, grid, 4326, area.shape)
            spread = float((share * area).sum()) * density
            real = theirs[carrier, name]
            off = max(off, abs(spread / real - 1))
            change = f"{100 * (spread / counted - 1):+.2f} %"
            print(
                f"| {name} | {carrier} | {counted:,.1f} | {spread:,.1f} | {change} | {real:,.1f} |"
            )
    print(f"\nLargest difference from PyPSA-Eur's own limits: {100 * off:.4f} %.")
    return int(off > 1e-4)


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1]), Path(sys.argv[2])))
