"""The available-land tool on small places whose cells can be counted by hand.

They need GDAL's Python, which the tool's image has (README.md, Tests)."""

import importlib.util
import json
import math
import os
import subprocess
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("osgeo")
# Beside this file's own folder, as in the repository and in the image.
HERE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(HERE.parent), str(HERE)]

import numpy as np  # noqa: E402
from osgeo import gdal, ogr, osr  # noqa: E402

import karta_tool  # noqa: E402
import shared  # noqa: E402

SPEC = importlib.util.spec_from_file_location("available_land_tool", HERE / "tool.py")
assert SPEC and SPEC.loader
tool = importlib.util.module_from_spec(SPEC)
sys.modules["available_land_tool"] = tool
SPEC.loader.exec_module(tool)

for module in (gdal, ogr, osr):
    module.UseExceptions()

# A corner in the middle of Estonia, on Europe's grid.
X, Y = 5_200_000, 4_000_000
NODATA = 255


def box(left: float, bottom: float, right: float, top: float) -> str:
    """A rectangle in cells of 100 m from the corner, as WKT in EPSG:3035."""
    points = [(left, bottom), (right, bottom), (right, top), (left, top), (left, bottom)]
    ring = ", ".join(f"{X + x * 100} {Y + y * 100}" for x, y in points)
    return f"POLYGON (({ring}))"


def line(*points: tuple[float, float]) -> str:
    """A line through places in cells, as WKT in EPSG:3035."""
    return f"LINESTRING ({', '.join(f'{X + x * 100} {Y + y * 100}' for x, y in points)})"


class Place:
    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.params: dict[str, Any] = {"technology": "onshore_wind", "region_field": "name"}
        self.notes: list[str] = []
        self.used: dict[str, Any] = {}
        self.inputs: dict[str, Path] = {}

    def vector(
        self,
        name: str,
        shapes: dict[str, str],
        epsg: int = 4326,
        options: Sequence[str] = (),
        **fields: Any,
    ) -> None:
        path = self.folder / f"{name}.gpkg"
        path.unlink(missing_ok=True)
        target = gdal.GetDriverByName("GPKG").Create(str(path), 0, 0, 0, gdal.GDT_Unknown)
        system, plane = tool.coordinate_system(f"EPSG:{epsg}"), tool.coordinate_system("EPSG:3035")
        layer = target.CreateLayer(name, system, ogr.wkbUnknown, list(options))
        layer.CreateField(ogr.FieldDefn("name", ogr.OFTString))
        for field, value in fields.items():
            kind = ogr.OFTString if isinstance(value, str) else ogr.OFTReal
            layer.CreateField(ogr.FieldDefn(field, kind))
        for label, wkt in shapes.items():
            feature = ogr.Feature(layer.GetLayerDefn())
            feature["name"] = label
            for field, value in fields.items():
                feature[field] = value
            if wkt:
                geometry = ogr.CreateGeometryFromWkt(wkt)
                geometry.Transform(osr.CoordinateTransformation(plane, system))
                feature.SetGeometryDirectly(geometry)
            layer.CreateFeature(feature)
        target.Close()
        self.inputs[name] = path

    def raster(
        self,
        cells: np.ndarray,
        left: int = 0,
        top: int = 100,
        nodata: int | None = NODATA,
        epsg: int | None = 3035,
        size: float = 100,
        bands: int = 1,
        kind: int = gdal.GDT_Byte,
        name: str = "landcover",
        unit: str = "",
    ) -> None:
        """``cells`` from north to south; ``left`` and ``top`` in cells from the corner."""
        path = self.folder / f"{name}.tif"
        rows, columns = cells.shape
        target = gdal.GetDriverByName("GTiff").Create(str(path), columns, rows, bands, kind)
        target.SetGeoTransform((X + left * 100, size, 0, Y + top * 100, 0, -size))
        if epsg:
            target.SetSpatialRef(tool.coordinate_system(f"EPSG:{epsg}"))
        if nodata is not None:
            target.GetRasterBand(1).SetNoDataValue(nodata)
        target.GetRasterBand(1).SetUnitType(unit)
        target.GetRasterBand(1).WriteArray(cells)
        target.Close()
        self.inputs[name] = path

    def heights(self, cells: np.ndarray, **options: Any) -> None:
        """Heights in metres. By default they reach 10 cells beyond the region on each side."""
        options = {"left": -10, "top": 110, "nodata": None, "kind": gdal.GDT_Float32} | options
        self.raster(cells, name="elevation", **options)

    def resource(self, cells: np.ndarray, **options: Any) -> None:
        """Values of wind or sun, one for each cell of the region by default."""
        self.raster(cells, name="resource", **({"kind": gdal.GDT_Float32} | options))

    def run(self, **params: Any) -> dict[str, dict[str, Any]]:
        work = Path(tempfile.mkdtemp(dir=self.folder))
        result = self.folder / "result.gpkg"
        result.unlink(missing_ok=True)
        checked = karta_tool.check_params(tool.MANIFEST, self.params | params)
        job = karta_tool.Job(self.inputs, checked, work, result, lambda report: None)
        tool.run(job)
        karta_tool._check_reported(job.used, job.notes)
        karta_tool.check_result(tool.MANIFEST, result)
        self.notes, self.used = job.notes, job.used
        dataset = gdal.OpenEx(str(result))
        return {feature["name"]: feature.items() for feature in dataset.GetLayer(0)}


@pytest.fixture
def place(tmp_path: Path) -> Place:
    """10 by 10 km of cropland, class 40, and one region that is all of it."""
    place = Place(tmp_path)
    place.vector("regions", {"A": box(0, 0, 100, 100)})
    place.raster(np.full((100, 100), 40))
    return place


def land(town: tuple[int, int] | None = None) -> np.ndarray:
    cells = np.full((100, 100), 40)
    if town:
        cells[town] = 50
    return cells


def fails(place: Place, message: str, **params: Any) -> None:
    with pytest.raises(karta_tool.ToolError) as error:
        place.run(**params)
    assert message in str(error.value)
    assert len(str(error.value)) <= karta_tool.MESSAGE_LENGTH


@pytest.mark.parametrize("name", ["fid", "FID", "Geom", "geom"])
def test_fields_with_names_a_file_uses_itself(place: Place, name: str) -> None:
    options = ["FID=karta_fid", "GEOMETRY_NAME=karta_geom"]
    shapes = {n: box(0, 0, 100, 100) for n in "AB"}
    place.vector("regions", shapes, options=options, **{name: "x"})
    assert [found[name] for found in place.run().values()] == ["x", "x"]
    place.vector("regions", shapes, options=options, **{name: 7.0})
    assert [found[name] for found in place.run().values()] == [7, 7]


# --- Counted by hand ----------------------------------------------------------------------


def test_all_of_it(place: Place) -> None:
    found = place.run()["A"]
    assert found["area_km2"] == pytest.approx(100, abs=0.001)
    assert found["available_km2"] == 100
    assert found["available_pct"] == 100
    assert found["unknown_pct"] == 0
    assert found["p_nom_max_mw"] == 300
    assert (found["technology"], found["mw_per_km2"]) == ("onshore_wind", 3)


def test_a_town_of_one_cell_in_the_middle(place: Place) -> None:
    # The cells whose centre is at most 10 cells away, row by row from the town's:
    # 21, then twice 19, 19, 19, 19, 17, 17, 15, 13, 9, 1. That is 317.
    assert 21 + 2 * (19 * 4 + 17 * 2 + 15 + 13 + 9 + 1) == 317
    place.raster(land((50, 50)))
    found = place.run()["A"]
    assert found["available_km2"] == pytest.approx(96.83, abs=1e-9)
    assert found["p_nom_max_mw"] == pytest.approx(290.49, abs=1e-9)


@pytest.mark.parametrize(
    ("metres", "cells"), [(0, 1), (99, 1), (100, 5), (141, 5), (142, 9), (999, 305), (1000, 317)]
)
def test_distances(place: Place, metres: float, cells: int) -> None:
    place.raster(land((50, 50)))
    found = place.run(settlement_distance_m=metres)["A"]
    assert found["available_km2"] == pytest.approx((10_000 - cells) / 100, abs=1e-9)


def test_solar_may_be_beside_a_town_and_on_it(place: Place) -> None:
    # PyPSA-Earth allows solar in class 50: roofs and yards.
    place.raster(land((50, 50)))
    found = place.run(technology="solar")["A"]
    assert (found["available_km2"], found["p_nom_max_mw"]) == (100, pytest.approx(460))


def test_a_town_just_across_the_border(place: Place) -> None:
    # The region is the left half. The town is in the first column right of it.
    place.vector("regions", {"A": box(0, 0, 50, 100), "B": box(50, 0, 100, 100)})
    place.raster(land((50, 50)))
    found = place.run()
    # Half a disc without its middle column, and with it: (317 - 21) / 2 and 148 + 21.
    assert found["A"]["available_km2"] == pytest.approx(50 - 1.48)
    assert found["B"]["available_km2"] == pytest.approx(50 - 1.69)


def test_a_town_outside_every_region(place: Place) -> None:
    # Two cells right of the grid: only the margin of the block has it.
    place.vector("regions", {"A": box(0, 0, 40, 100)})
    place.raster(land((50, 41)))
    # Columns 2 to 10 of the disc, one side: 19 + 19 + 19 + 17 + 17 + 15 + 13 + 9 + 1.
    assert place.run()["A"]["available_km2"] == pytest.approx(40 - 1.29)


def test_a_town_beyond_the_raster_cannot_be_seen(place: Place) -> None:
    place.raster(land((50, 50))[:, :50])
    found = place.run()["A"]
    assert (found["available_km2"], found["unknown_pct"]) == (50, 50)


# --- Unknown, borders and shapes ----------------------------------------------------------


def test_nodata_counts_as_unavailable_and_is_reported(place: Place) -> None:
    cells = land()
    cells[:10] = NODATA
    cells[10:15] = 0  # Copernicus: unknown.
    cells[15:20] = 80  # Water is known, and not allowed.
    place.raster(cells)
    found = place.run()["A"]
    assert (found["available_km2"], found["unknown_pct"]) == (80, 15)
    assert any(note.startswith("A: more than 1 % of the land cover") for note in place.notes)
    assert place.run(unknown_classes=[])["A"]["unknown_pct"] == 10


def test_nodata_that_is_an_allowed_class_stays_unknown(place: Place) -> None:
    cells = land()
    cells[:10] = 20
    place.raster(cells, nodata=20)
    found = place.run()["A"]
    assert (found["available_km2"], found["unknown_pct"]) == (90, 10)


def test_a_raster_without_nodata(place: Place) -> None:
    place.raster(land()[:, :60], nodata=None)
    found = place.run()["A"]
    assert (found["available_km2"], found["unknown_pct"]) == (60, 40)


def test_a_region_across_the_edge_of_the_raster(place: Place) -> None:
    place.vector("regions", {"A": box(-50, -50, 50, 50)})
    found = place.run()["A"]
    assert found["area_km2"] == pytest.approx(100, abs=0.001)
    assert (found["available_km2"], found["available_pct"]) == (25, 25)
    assert found["unknown_pct"] == 75


def test_overlapping_regions_are_counted_each_for_itself(place: Place) -> None:
    place.vector(
        "regions",
        {"all": box(0, 0, 100, 100), "left": box(0, 0, 60, 100), "again": box(0, 0, 60, 100)},
    )
    found = place.run()
    assert [found[name]["available_km2"] for name in ("all", "left", "again")] == [100, 60, 60]


def test_neighbours_whose_border_runs_through_cell_centres(place: Place) -> None:
    # In EPSG:3035, so that the border is exactly there. No cell twice, and none lost.
    place.vector("regions", {"A": box(0, 0, 33.5, 100), "B": box(33.5, 0, 100, 100)}, epsg=3035)
    found = place.run()
    assert found["A"]["available_km2"] + found["B"]["available_km2"] == pytest.approx(100)


def test_a_multipolygon_with_a_hole(place: Place) -> None:
    parts = [box(0, 0, 10, 10), box(20, 20, 40, 40)]
    hole = box(25, 25, 30, 30).removeprefix("POLYGON (").removesuffix(")")
    second = parts[1].removeprefix("POLYGON (").removesuffix(")")
    first = parts[0].removeprefix("POLYGON (").removesuffix(")")
    place.vector("regions", {"A": f"MULTIPOLYGON (({first}), ({second}, {hole}))"})
    found = place.run()["A"]
    assert found["available_km2"] == 1 + 4 - 0.25
    assert found["area_km2"] == pytest.approx(4.75, abs=0.001)


def test_parts_that_overlap_do_not_cancel_each_other(place: Place) -> None:
    first, second = (
        box(*corners).removeprefix("POLYGON (").removesuffix(")")
        for corners in ((0, 0, 20, 20), (10, 0, 30, 20))
    )
    twice = f"MULTIPOLYGON (({first}), ({second}))"
    place.vector("regions", {"A": twice, "all": box(0, 0, 100, 100)})
    place.vector("excluded_areas", {"x": twice})
    found = place.run()
    assert found["A"]["area_km2"] == pytest.approx(6, abs=0.001)
    assert (found["A"]["available_km2"], found["all"]["available_km2"]) == (0, 94)


def test_excluded_areas(place: Place) -> None:
    place.run()
    assert place.notes[0] == (
        "Not given, so not taken out: steep land, nature, water, roads, excluded areas. Where"
        " there is any, the result is too high."
    )
    assert place.used["excluded_areas"] is False
    place.vector("excluded_areas", {"x": box(0, 0, 30, 100), "y": box(20, 0, 40, 100)})
    assert place.run()["A"]["available_km2"] == 60
    assert place.notes == [
        "Not given, so not taken out: steep land, nature, water, roads. Where there is any, the"
        " result is too high.",
        "The land cover has no settlement here (class 50), so the distance of 1000 m changed"
        " nothing. Check the class numbers.",
    ]
    place.vector("excluded_areas", {})  # Given, and empty: that is an answer.
    assert place.run()["A"]["available_km2"] == 100
    assert "excluded areas" not in place.notes[0]


def test_a_region_smaller_than_a_cell(place: Place) -> None:
    place.vector("regions", {"A": box(0, 0, 100, 100), "tiny": box(10.1, 10.1, 10.4, 10.4)})
    found = place.run()["tiny"]
    assert found["area_km2"] == pytest.approx(0.0009, abs=1e-6)
    assert [found[f] for f in ("available_km2", "available_pct", "p_nom_max_mw")] == [None] * 3
    assert "tiny: smaller than a cell, so there is no result. Use smaller cells." in place.notes
    assert place.run(cell_m=10)["tiny"]["available_km2"] == pytest.approx(0.0009)


def test_a_region_without_a_shape_stays(place: Place) -> None:
    place.vector("regions", {"A": box(0, 0, 100, 100), "none": ""})
    found = place.run()
    assert (found["none"]["area_km2"], found["none"]["p_nom_max_mw"]) == (None, None)


def test_fields_stay_and_an_earlier_result_is_replaced(place: Place) -> None:
    place.vector("regions", {"A": box(0, 0, 100, 100)}, people=1.5, Technology="old")
    found = place.run()["A"]
    assert (found["people"], found["technology"]) == (1.5, "onshore_wind")
    assert "they were replaced: Technology" in place.notes[-1]


def test_blocks_change_nothing(place: Place, monkeypatch: pytest.MonkeyPatch) -> None:
    rng = np.random.default_rng(7)
    place.raster(rng.choice([20, 40, 50, 80, 255], (100, 100), p=[0.4, 0.5, 0.004, 0.09, 0.006]))
    place.vector("regions", {"A": box(3, 5, 97.3, 91), "B": box(-5, 40, 60, 120)})
    place.vector("excluded_areas", {"x": box(20, 20, 45.5, 33)})
    place.vector("roads", {"r": line((-5, 12.3), (40, 60.7), (110, 71))})
    place.heights(rng.random((120, 120)) * 20)
    place.resource(rng.random((100, 100)) + 5)
    rules = {"max_slope_pct": 8, "roads_distance_m": 730, "excluded_areas_distance_m": 210}
    whole = place.run(**rules)
    assert 0 < whole["A"]["available_km2"] < 50
    monkeypatch.setattr(tool, "BLOCK", 7)
    monkeypatch.setattr(tool, "STRIP", 3)
    parts = place.run(**rules)
    for name in "AB":  # A sum of fractions depends a little on their order.
        mean = whole[name].pop("resource_mean")
        assert parts[name].pop("resource_mean") == pytest.approx(mean, rel=1e-12)
    assert parts == whole


def test_distances_against_every_pair_of_cells() -> None:
    rng = np.random.default_rng(3)
    for share in (0, 0.001, 0.01, 0.2):
        for reach in (0.5, 1, 1.5, 3.7, 10, 60):
            marked = rng.random((40, 50)) < share
            towns = np.argwhere(marked)
            wanted = np.zeros_like(marked)
            for row, column in np.ndindex(marked.shape):
                away = np.hypot(*(towns - [row, column]).T)
                wanted[row, column] = (away <= reach).any()
            assert (tool.within(marked, reach) == wanted).all()


# --- Land rules ---------------------------------------------------------------------------

EAST = np.tile(np.arange(120.0), (120, 1))
"""The column of each cell of a height raster."""


@pytest.mark.parametrize(("limit", "left"), [(9.9, 0), (10, 100), (10.1, 100)])
def test_an_even_slope(place: Place, limit: float, left: float) -> None:
    # 10 m up in each cell of 100 m.
    place.heights(EAST * 10)
    found = place.run(max_slope_pct=limit)["A"]
    assert (found["available_km2"], found["unknown_slope_pct"]) == (left, 0)
    assert place.used["max_slope_pct"] == limit
    assert place.used["elevation_cell_m"] == pytest.approx(100, abs=0.1)


@pytest.mark.parametrize(("limit", "left"), [(14, 0), (15, 100)])
def test_a_slope_across_the_cells(place: Place, limit: float, left: float) -> None:
    # 10 % to the east and 10 % to the north: the square root of 200 is 14.14.
    place.heights((EAST - EAST.T) * 10)
    assert place.run(max_slope_pct=limit)["A"]["available_km2"] == left


@pytest.mark.parametrize(("limit", "left"), [(5, 49), (15, 50), (25, 100)])
def test_a_slope_that_begins_half_way(place: Place, limit: float, left: float) -> None:
    # Flat up to column 49 of the region, then 20 m up in each cell. Column 49 has a flat
    # neighbour on one side and one 20 m higher on the other: 10 %.
    place.heights(np.maximum(EAST - 10 - 49, 0) * 20)
    assert place.run(max_slope_pct=limit)["A"]["available_km2"] == left


def test_heights_that_end_at_the_border(place: Place) -> None:
    # The outer ring of 396 cells has no neighbour on one side.
    place.heights(np.zeros((100, 100)), left=0, top=100)
    found = place.run(max_slope_pct=5)["A"]
    assert found["available_km2"] == pytest.approx(96.04)
    assert found["unknown_slope_pct"] == pytest.approx(3.96)
    assert found["unknown_pct"] == 0
    assert any(note.startswith("A: more than 1 % of the slope is unknown") for note in place.notes)


@pytest.mark.parametrize("hole", [-9999.0, math.nan, math.inf])
def test_a_hole_in_the_heights(place: Place, hole: float) -> None:
    # One cell without a height: it and its eight neighbours have no slope.
    heights = np.zeros((120, 120))
    heights[60, 60] = hole
    place.heights(heights, nodata=-9999)
    found = place.run(max_slope_pct=5)["A"]
    assert found["available_km2"] == pytest.approx(99.91)
    assert found["unknown_slope_pct"] == pytest.approx(0.09)


def test_finer_heights_are_averaged(place: Place) -> None:
    # Cells of 10 m that go up and down by 20 m: rough, but level at 100 m.
    rough = np.indices((1200, 1200)).sum(axis=0) % 2 * 20.0
    place.heights(rough, size=10)
    assert place.run(max_slope_pct=1)["A"]["available_km2"] == 100
    assert not any("The elevation has cells" in note for note in place.notes)


def test_coarser_heights_give_a_note(place: Place) -> None:
    # Cells of 1 km, 100 m up in each: 10 % between them.
    place.heights(np.tile(np.arange(14.0) * 100, (14, 1)), left=-20, top=120, size=1000)
    assert place.run(max_slope_pct=10.1)["A"]["available_km2"] == 100
    assert any("cells of about 1000 m, larger than the grid's 100 m" in n for n in place.notes)
    assert place.run(max_slope_pct=9.9)["A"]["available_km2"] == 0


AROUND = {
    # Around a square of 10 by 10 cells. The centres beside it are 50 m away, then 150 m.
    # Those across a corner are 71, 158 and 212 m away.
    0: 100,
    49: 100,
    50: 100 + 40,
    60: 100 + 40,
    100: 100 + 40 + 4,
    160: 100 + 40 + 4 + 40 + 8,
}


@pytest.mark.parametrize("name", ["nature", "water", "roads", "excluded_areas"])
@pytest.mark.parametrize(("metres", "cells"), AROUND.items())
def test_a_distance_around_an_area(place: Place, name: str, metres: float, cells: int) -> None:
    place.vector(name, {"x": box(45, 45, 55, 55)}, epsg=3035)
    found = place.run(**{f"{name}_distance_m": metres})["A"]
    assert found["available_km2"] == pytest.approx(100 - cells / 100, abs=1e-9)
    assert (place.used[name], place.used[f"{name}_distance_m"]) == (True, metres)


@pytest.mark.parametrize("name", ["water", "roads"])
@pytest.mark.parametrize(("metres", "columns"), [(49, 0), (50, 2), (60, 2), (160, 4)])
def test_a_line_between_two_columns(place: Place, name: str, metres: float, columns: int) -> None:
    place.vector(name, {"x": line((50, -20), (50, 120))}, epsg=3035)
    found = place.run(**{f"{name}_distance_m": metres})["A"]
    assert found["available_km2"] == pytest.approx(100 - columns)


def test_a_road_outside_every_region(place: Place) -> None:
    # 200 m right of the region: the centres of its last column are 250 m away.
    place.vector("roads", {"x": line((102, -20), (102, 120))}, epsg=3035)
    assert place.run(roads_distance_m=260)["A"]["available_km2"] == pytest.approx(99)
    assert place.run(roads_distance_m=240)["A"]["available_km2"] == 100


def test_shapes_too_far_away_are_left_out(place: Place) -> None:
    # One left out on each side, and one kept: its distance reaches the last column.
    far = [box(-9, 0, -3, 9), box(103, 0, 109, 9), box(0, -9, 9, -3), box(0, 103, 9, 109)]
    shapes = {str(i): shape for i, shape in enumerate(far)}
    place.vector("nature", shapes | {"near": box(102, 0, 104, 100)}, epsg=3035)
    work = gdal.GetDriverByName("GPKG").Create(str(place.folder / "w.gpkg"), 0, 0, 0)
    extent = (X, X + 10_000, Y, Y + 10_000)
    plane = tool.coordinate_system("EPSG:3035")
    kept = tool.to_plane(
        place.inputs["nature"], "nature", work, "n", plane, distance=260, extent=extent
    )
    assert kept.GetFeatureCount() == 1
    # Column 99, 250 m away, in the 100 rows of the shape.
    assert place.run(nature_distance_m=260)["A"]["available_km2"] == pytest.approx(99)


def test_land_under_two_rules_is_taken_out_once(place: Place) -> None:
    # Two columns beside the road, a square of 100 cells, and 20 cells that are in both.
    place.vector("roads", {"x": line((50, -20), (50, 120))}, epsg=3035)
    place.vector("nature", {"x": box(45, 45, 55, 55)}, epsg=3035)
    assert place.run(roads_distance_m=60)["A"]["available_km2"] == pytest.approx(97.2)


def test_many_roads_in_one_shape(place: Place) -> None:
    # Two roads that cross: two columns and two rows, with four cells in both.
    first, second = (line(*ends)[10:] for ends in (((50, -9), (50, 109)), ((-9, 50), (109, 50))))
    place.vector("roads", {"x": f"MULTILINESTRING ({first}, {second})"}, epsg=3035)
    assert place.run(roads_distance_m=60)["A"]["available_km2"] == pytest.approx(96.04)


@pytest.mark.parametrize("name", ["water", "roads"])
def test_lines_and_areas_in_one_layer(place: Place, name: str) -> None:
    # Two columns beside the line. A square of 100 cells in the corner of the region, and the 10
    # cells beside each of its two sides that face inwards.
    shapes = {"line": line((50, -20), (50, 120)), "area": box(0, 0, 10, 10)}
    place.vector(name, shapes, epsg=3035)
    found = place.run(**{f"{name}_distance_m": 60})["A"]
    assert found["available_km2"] == pytest.approx(100 - 2 - 1.2)
    # Without a distance the line would be lost, so the whole layer is refused.
    fails(place, f"The {name} have lines.")


def test_no_setting_has_the_name_of_an_input() -> None:
    inputs = {entry["name"] for entry in tool.MANIFEST["inputs"]}
    assert not inputs & set(tool.MANIFEST["params"]["properties"])


def test_every_rule_at_once_has_room_for_its_notes(place: Place) -> None:
    place.vector("regions", {"A": box(0, 0, 100, 100), "t": box(1.1, 1.1, 1.2, 1.2)}, area_km2=1.0)
    place.raster(land()[:, :60])
    place.heights(np.zeros((6, 6)), left=0, top=100, size=1000)
    place.run(max_slope_pct=5)  # Fails when there are more than five.
    assert "more than 1 % of the land cover or the slope is unknown" in place.notes[1]
    place.resource(np.zeros((100, 30)))
    place.run(max_slope_pct=5)
    assert len(place.notes) == 5
    assert "no value of wind or sun" in " ".join(place.notes)
    assert place.notes[-1].endswith("they were replaced: area_km2.")


# --- Wind or sun on the land that is left -------------------------------------------------

COLUMNS = np.tile(np.arange(100.0), (100, 1))
"""The column of each cell of the region, as its value: 0 to 99."""


def quality(found: dict[str, Any]) -> tuple[Any, Any]:
    return found["resource_mean"], found["unknown_resource_pct"]


def test_the_average_of_all_the_land(place: Place) -> None:
    without = place.run()["A"]
    assert quality(without) == (None, None)
    place.resource(COLUMNS, unit="m/s")
    found = place.run()["A"]
    assert quality(found) == (49.5, 0)
    assert place.used["resource"] is True
    assert place.used["resource_unit"] == "m/s"
    assert place.used["resource_cell_m"] == pytest.approx(100, abs=0.1)
    same = {name: value for name, value in found.items() if "resource" not in name}
    assert same.items() <= without.items()  # It changes no other number.


def test_only_the_land_that_is_left_counts(place: Place) -> None:
    place.resource(COLUMNS)
    place.vector("nature", {"x": box(50, 0, 100, 100)}, epsg=3035)
    assert quality(place.run()["A"]) == (24.5, 0)


def test_each_region_has_its_own_average(place: Place) -> None:
    shapes = {"all": box(0, 0, 100, 100), "left": box(0, 0, 10, 100), "right": box(90, 0, 100, 9)}
    place.vector("regions", shapes, epsg=3035)
    place.resource(COLUMNS)
    found = place.run()
    assert [quality(found[name])[0] for name in shapes] == [49.5, 4.5, 94.5]


@pytest.mark.parametrize("hole", [-9999.0, math.nan, math.inf])
def test_land_without_a_value_is_left_out(place: Place, hole: float) -> None:
    # The left quarter has none. The others are 25 to 99.
    cells = COLUMNS.copy()
    cells[:, :25] = hole
    place.resource(cells, nodata=-9999)
    found = place.run()["A"]
    assert quality(found) == (62, 25)
    assert found["available_km2"] == 100
    assert any("no value of wind or sun" in note for note in place.notes)


def test_no_value_at_all_is_not_zero(place: Place) -> None:
    place.resource(COLUMNS, left=500)
    assert quality(place.run()["A"]) == (None, 100)
    place.resource(COLUMNS)
    place.vector("nature", {"x": box(-1, -1, 101, 101)}, epsg=3035)
    assert quality(place.run()["A"]) == (None, None)  # No land is left.
    place.resource(np.zeros((100, 100)), nodata=None)
    del place.inputs["nature"]
    assert quality(place.run()["A"]) == (0, 0)  # A real zero stays one.


def test_finer_and_coarser_values(place: Place) -> None:
    # Cells of 50 m, 0 and 2 in turn: 1 on average. Cells of 1 km with one value stay that value.
    place.resource(np.indices((200, 200)).sum(axis=0) % 2 * 2.0, size=50)
    assert quality(place.run()["A"]) == (1, 0)
    place.resource(np.full((14, 14), 7.5), left=-20, top=120, size=1000)
    assert quality(place.run()["A"]) == (7.5, 0)


# --- Coordinate systems -------------------------------------------------------------------


@pytest.mark.parametrize("code", ["EPSG:3035", "EPSG:6933", "EPSG:8857", "ESRI:102013", "auto"])
def test_equal_area_systems(code: str) -> None:
    tool.equal_area_system(code, (22, 28, 57, 60))


@pytest.mark.parametrize(
    ("code", "message"),
    [
        ("EPSG:3857", "EPSG:3857 isn't equal-area: areas are up to"),
        ("EPSG:32635", "isn't equal-area"),
        ("EPSG:3301", "isn't equal-area"),
        # A sphere's formula used on the ellipsoid, as PROJ does it: 0.3 % off here.
        ("ESRI:54009", "ESRI:54009 isn't equal-area"),
        ("EPSG:4326", "isn't a flat coordinate system in metres"),
        ("EPSG:999999", "There is no coordinate system EPSG:999999."),
        ("+proj=laea +nadgrids=/etc/passwd", "must be a code"),
        ("/etc/passwd", "must be a code"),
        ("EPSG:3035+5773", "must be a code"),
    ],
)
def test_systems_it_refuses(code: str, message: str) -> None:
    with pytest.raises(karta_tool.ToolError) as error:
        tool.equal_area_system(code, (22, 28, 57, 60))
    assert message in str(error.value)


def test_europes_system_elsewhere(place: Place) -> None:
    kenya = "POLYGON ((37 0, 37.1 0, 37.1 0.1, 37 0.1, 37 0))"
    path = place.folder / "regions.gpkg"
    path.unlink()
    target = gdal.GetDriverByName("GPKG").Create(str(path), 0, 0, 0, gdal.GDT_Unknown)
    layer = target.CreateLayer("r", tool.coordinate_system("EPSG:4326"), ogr.wkbPolygon)
    layer.CreateField(ogr.FieldDefn("name", ogr.OFTString))
    feature = ogr.Feature(layer.GetLayerDefn())
    feature["name"] = "K"
    feature.SetGeometryDirectly(ogr.CreateGeometryFromWkt(kenya))
    layer.CreateFeature(feature)
    target.Close()
    fails(place, "Write auto as the coordinate system.")
    cells = np.full((30, 30), 40)
    raster = gdal.GetDriverByName("GTiff").Create(str(place.inputs["landcover"]), 30, 30, 1)
    raster.SetGeoTransform((36.9, 0.01, 0, 0.2, 0, -0.01))
    raster.SetSpatialRef(tool.coordinate_system("EPSG:4326"))
    raster.GetRasterBand(1).WriteArray(cells)
    raster.Close()
    found = place.run(crs="auto")["K"]
    # 0.1 degrees at the equator: 11.132 km by 11.057 km.
    assert found["area_km2"] == pytest.approx(123.09, abs=0.02)
    assert found["available_km2"] == pytest.approx(123.09, rel=0.01)
    assert place.used["crs"].startswith("+proj=laea +lat_0=0.05 +lon_0=37.05")


def test_long_borders_follow_the_map(place: Place) -> None:
    # A box of 10 by 2 degrees with corners only. Its area on the ellipsoid, with borders along
    # the parallels, is known: not that of the straight lines between the corners on the plane.
    wgs84 = tool.coordinate_system("EPSG:4326")
    box_ = ogr.CreateGeometryFromWkt("POLYGON ((20 55, 30 55, 30 57, 20 57, 20 55))")
    fine = box_.Clone()
    fine.Segmentize(0.001)
    fine.AssignSpatialReference(wgs84)
    path = place.folder / "regions.gpkg"
    path.unlink()
    target = gdal.GetDriverByName("GPKG").Create(str(path), 0, 0, 0, gdal.GDT_Unknown)
    layer = target.CreateLayer("r", wgs84, ogr.wkbPolygon)
    layer.CreateField(ogr.FieldDefn("name", ogr.OFTString))
    feature = ogr.Feature(layer.GetLayerDefn())
    feature["name"] = "A"
    feature.SetGeometryDirectly(box_)
    layer.CreateFeature(feature)
    target.Close()
    place.raster(np.full((60, 90), 40), left=-6000, top=3000, size=10_000)
    found = place.run(cell_m=1000)["A"]
    assert found["area_km2"] == pytest.approx(fine.GeodesicArea() / 1e6, rel=1e-5)


# --- What it refuses ----------------------------------------------------------------------


def test_a_wrong_class_list(place: Place) -> None:
    fails(
        place,
        "None of the allowed classes (1, 2) is in the regions. The land cover has 40 there.",
        classes=[1, 2],
    )
    fails(place, "Class 0 can't be both allowed and unknown.", classes=[0, 40])


def test_a_raster_of_another_place(place: Place) -> None:
    place.raster(land(), left=5000)
    fails(place, "The land cover has no values where the regions are.")


def test_too_many_cells(place: Place, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tool, "MAX_CELLS", 100_000)
    fails(place, "Use cells of about 40 m, or fewer regions.", cell_m=10)
    fails(place, "more than 1000 cells", cell_m=10, settlement_distance_m=20_000)


def test_rasters_it_cannot_use(place: Place) -> None:
    place.raster(land(), bands=3)
    fails(place, "must have one band, not 3")
    place.raster(land(), kind=gdal.GDT_Float32)
    fails(place, "must have whole numbers of up to 32 bits as classes, but it is Float32")
    place.raster(land(), epsg=None)
    fails(place, "The land cover has no coordinate system.")
    place.inputs["landcover"].write_bytes(b"II*\0" + b"\xff" * 100)
    fails(place, "A file can't be read")


def test_regions_it_cannot_use(place: Place) -> None:
    place.vector("regions", {"A": f"POINT ({X} {Y})"})
    fails(place, "The regions must be polygons, but one is a POINT.")
    place.vector("regions", {})
    fails(place, "There are no regions.")
    place.vector("regions", {"A": ""})
    fails(place, "The regions have no shapes.")
    place.vector("regions", {"A": box(0, 0, 100, 100)})
    fails(place, "The regions have no field iso.", region_field="iso")


def test_settings_without_their_layer(place: Place) -> None:
    fails(place, "no elevation raster to measure it on", max_slope_pct=5)
    for name in ("nature", "water", "roads", "excluded_areas"):
        fails(place, f"or set {name}_distance_m to 0.", **{f"{name}_distance_m": 1})
    place.heights(np.zeros((120, 120)))
    fails(place, "no maximum slope. Set max_slope_pct")


def test_layers_it_cannot_use(place: Place) -> None:
    for name in ("water", "roads"):
        place.vector(name, {"x": line((0, 0), (9, 9))})
        fails(place, f"A line has no area, so nothing would be taken out. Set {name}_distance_m")
        place.vector(name, {"x": f"POINT ({X} {Y})"})
        fails(place, f"The {name} must be lines or polygons, but one is a POINT.")
        del place.inputs[name]
    place.vector("nature", {"x": line((0, 0), (9, 9))})
    fails(place, "The nature must be polygons, but one is a LINESTRING.", nature_distance_m=100)


def test_heights_it_cannot_use(place: Place) -> None:
    flat = np.zeros((120, 120))
    place.heights(flat, bands=2)
    fails(place, "The elevation must have one band, not 2.", max_slope_pct=5)
    place.heights(flat, epsg=None)
    fails(place, "The elevation has no coordinate system.", max_slope_pct=5)
    place.heights(flat, unit="ft")
    fails(place, "The heights are in ft. Convert them to metres.", max_slope_pct=5)
    place.heights(flat, left=5000)
    fails(place, "The elevation has no values where the regions are.", max_slope_pct=5)


def test_values_it_cannot_use(place: Place) -> None:
    place.resource(COLUMNS, bands=2)
    fails(place, "The raster of wind or sun must have one band, not 2.")
    place.resource(COLUMNS, epsg=None)
    fails(place, "The raster of wind or sun has no coordinate system.")
    place.resource(COLUMNS)
    raster = gdal.OpenEx(str(place.inputs["resource"]), gdal.OF_RASTER | gdal.OF_UPDATE)
    raster.GetRasterBand(1).SetScale(0.1)
    raster.Close()
    fails(place, "is stored with a scale or an offset. Save it as plain values.")


def test_overviews_are_not_read(place: Place) -> None:
    # A raster of 10 m cells with overviews of averages, in which 40 beside 80 gives 60:
    # an allowed class that isn't there.
    fine = np.full((1000, 1000), 40)
    fine[:, ::2] = 80
    place.raster(fine, size=10)
    raster = gdal.OpenEx(str(place.inputs["landcover"]), gdal.OF_RASTER | gdal.OF_UPDATE)
    raster.BuildOverviews("AVERAGE", [2, 4, 8])
    raster.Close()
    place.run()
    fails(place, "The land cover has", classes=[60])


def test_a_shape_with_corners_almost_in_one_place_is_not_lost(place: Place) -> None:
    # Triangles whose tip has a few corners within some nanometres of each other, in any order.
    # Of about one in a thousand GDAL's usual repair keeps nothing.
    lost = 0
    random = np.random.default_rng(3)
    with gdal.quiet_errors():
        for _ in range(4000):
            count = int(random.integers(3, 7))
            tip = random.integers(-3, 4, (count, 2)) * 1e-9 * 10 ** random.integers(0, 2)
            turn = random.random() * 2 * math.pi
            far = [(10_000 * math.cos(way), 10_000 * math.sin(way)) for way in (turn, turn + 0.8)]
            corners = [*tip, *(far if random.random() < 0.5 else far[::-1])]
            ring = ", ".join(f"{X + x:.17g} {Y + y:.17g}" for x, y in [*corners, corners[0]])
            shape = ogr.CreateGeometryFromWkt(f"POLYGON (({ring}))")
            if shape.IsValid():
                continue
            alone = shape.MakeValid(["METHOD=STRUCTURE", "KEEP_COLLAPSED=NO"])
            lost += alone is None or alone.GetArea() < 1e6
            kept = shared.clean_shape(shape, "regions", False)
            assert kept is not None
            assert kept.GetArea() == pytest.approx(5e7 * math.sin(0.8), rel=1e-6)
    assert lost  # Or this test shows nothing.


def test_the_command_line(place: Place, tmp_path: Path) -> None:
    (tmp_path / "p.json").write_text(json.dumps(place.params))
    files = [f"--input={name}={path}" for name, path in place.inputs.items()]
    done = subprocess.run(  # noqa: S603
        [sys.executable, str(HERE / "tool.py"), "check", *files, "--params", "p.json"],
        cwd=tmp_path,
        env=os.environ | {"PYTHONPATH": str(HERE.parent)},
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0, done.stdout + done.stderr
    assert "ok      a whole run" in done.stdout


def test_used(place: Place) -> None:
    place.run(classes=[40, 20], mw_per_km2=5)
    assert place.used == {
        "technology": "onshore_wind",
        "mw_per_km2": 5,
        "classes": [20, 40],
        "settlement_distance_m": 1000,
        "settlement_classes": [50],
        "unknown_classes": [0],
        "cell_m": 100,
        "crs": "EPSG:3035",
        "max_slope_pct": None,
        "elevation_cell_m": None,
        "resource": False,
        "resource_cell_m": None,
        "resource_unit": None,
        "nature": False,
        "nature_distance_m": 0,
        "water": False,
        "water_distance_m": 0,
        "roads": False,
        "roads_distance_m": 0,
        "excluded_areas": False,
        "excluded_areas_distance_m": 0,
    }
    assert not math.isnan(place.used["cell_m"])
