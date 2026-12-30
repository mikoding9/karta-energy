# SPDX-License-Identifier: MIT
"""Takes from a finished run of PyPSA-Eur what a comparison needs: a few files of many.

python3 place.py PYPSA_EUR FOLDER

Runs with PyPSA-Eur's own Python. The land cover, the protected areas and the settings are those
that PyPSA-Eur used, so only the way of counting can differ. FOLDER gets a place for the tool, in
the form that ../compare/run-tool.sh reads, PyPSA-Eur's own limits, and its network before and
after it was solved.
"""

import json
import shutil
import sys
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio
import xarray as xr
import yaml
from rasterio.features import shapes
from rasterio.windows import Window, from_bounds
from shapely.geometry import shape

RUN = "test-elec"
HORIZON = 2050
AROUND = 5000
"""Metres around the regions: more than the distance to settlement."""
PLANE = "EPSG:3035"
CARRIERS = {"onwind": "onshore_wind", "solar": "solar", "solar-hsat": "solar"}


def cut(source: Path, bounds: np.ndarray) -> tuple[np.ndarray, rasterio.Affine]:
    """Whole cells, so that none is moved. Unknown ones become 255."""
    with rasterio.open(source) as raster:
        print(f"{source.name}: {raster.res} m, {raster.dtypes[0]}, nodata {raster.nodata}")
        print(f"  coordinate system: {raster.crs and raster.crs.to_string()[:80]}")
        window = from_bounds(*bounds, raster.transform)
        left, top = int(np.floor(window.col_off)), int(np.floor(window.row_off))
        right = int(np.ceil(window.col_off + window.width))
        bottom = int(np.ceil(window.row_off + window.height))
        window = Window(left, top, right - left, bottom - top)
        cells = raster.read(1, window=window)
        known = (
            np.ones(cells.shape, dtype=bool) if raster.nodata is None else cells != raster.nodata
        )
        transform = raster.window_transform(window)
    known &= (cells >= 0) & (cells < 255)
    found = np.where(known, cells, 255).astype(np.uint8)
    values, counts = np.unique(found, return_counts=True)
    print(f"  cells of each value: {dict(zip(values.tolist(), counts.tolist(), strict=True))}")
    return found, transform


def main(model: Path, folder: Path) -> None:
    resources = model / "resources" / RUN
    config = yaml.safe_load((model / "config" / "config.default.yaml").read_text())["renewable"]
    regions = gpd.read_file(resources / "onshore_regions.geojson")[["name", "geometry"]]
    west, south, east, north = regions.to_crs(PLANE).total_bounds
    bounds = np.array([west - AROUND, south - AROUND, east + AROUND, north + AROUND])

    data = folder / "data"
    data.mkdir(parents=True)
    regions.to_file(data / "regions.gpkg", layer="regions", driver="GPKG")
    [corine] = (model / "data").glob("corine/**/corine.tif")
    cells, transform = cut(corine, bounds)
    profile = {"driver": "GTiff", "count": 1, "dtype": "uint8", "nodata": 255, "crs": PLANE}
    profile |= {"height": cells.shape[0], "width": cells.shape[1], "compress": "deflate"}
    with rasterio.open(data / "landcover.tif", "w", transform=transform, **profile) as out:
        out.write(cells, 1)
    [natura] = (model / "data").glob("natura/**/natura.tiff")
    cells, transform = cut(natura, bounds)
    inside = (cells != 0) & (cells != 255)
    areas = [shape(area) for area, _ in shapes(inside.astype(np.uint8), inside, 4, transform)]
    nature = gpd.GeoDataFrame({"id": range(len(areas))}, geometry=areas, crs=PLANE)
    nature.to_file(data / "nature.gpkg", layer="nature", driver="GPKG")
    print(f"{len(regions)} regions, {len(areas)} pieces of protected land")

    limits = []
    for carrier, technology in CARRIERS.items():
        settings = config[carrier]
        if not settings["natura"] or settings["excluder_resolution"] != 100:
            sys.exit(f"PyPSA-Eur has other settings for {carrier} than this comparison expects.")
        corine = settings["corine"]
        if isinstance(corine, list):
            corine = {"grid_codes": corine}
        params = {
            "technology": technology,
            "region_field": "name",
            "mw_per_km2": settings["capacity_per_sqkm"],
            "classes": corine["grid_codes"],
            "settlement_distance_m": corine.get("distance", 0),
            "settlement_classes": corine.get("distance_grid_codes", [1, 2, 3, 4, 5, 6]),
        }
        # A place for each carrier: the tool knows no second kind of solar.
        place = folder / "places" / carrier
        place.mkdir(parents=True)
        for file in data.iterdir():
            shutil.copy(file, place / file.name)
        (place / f"{technology}.params.json").write_text(json.dumps(params))
        with xr.open_dataset(resources / f"profile_{carrier}.nc") as found:
            most = found["p_nom_max"].sum("bin").to_series()
        limits.append(pd.DataFrame({"carrier": carrier, "p_nom_max": most}).reset_index())
    pd.concat(limits)[["bus", "carrier", "p_nom_max"]].to_csv(folder / "theirs.csv", index=False)
    shutil.rmtree(data)
    shutil.copy(resources / "networks" / f"composed_{HORIZON}.nc", folder / "composed.nc")
    solved = model / "results" / RUN / "networks" / f"solved_{HORIZON}.nc"
    shutil.copy(solved, folder / "solved.nc")


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
