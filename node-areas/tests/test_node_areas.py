"""The node-areas tool on small places whose areas can be worked out by hand.

They need GDAL's Python, which the tool's image has (README.md, Tests)."""

import contextlib
import importlib.util
import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("osgeo")
HERE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(HERE.parent)]

import numpy as np  # noqa: E402
from osgeo import gdal, ogr, osr  # noqa: E402

import karta_tool  # noqa: E402
import shared  # noqa: E402


def load(name: str, path: Path) -> Any:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


tool = load("node_areas_tool", HERE / "tool.py")

for module in (gdal, ogr, osr):
    module.UseExceptions()

# A corner in the middle of Estonia, on Europe's grid.
X, Y = 5_200_000, 4_000_000


def box(left: float, bottom: float, right: float, top: float) -> str:
    """A rectangle in km from the corner, as WKT in EPSG:3035."""
    points = [(left, bottom), (right, bottom), (right, top), (left, top), (left, bottom)]
    return f"POLYGON (({', '.join(f'{X + x * 1000} {Y + y * 1000}' for x, y in points)}))"


def at(x: float, y: float) -> str:
    return f"POINT ({X + x * 1000} {Y + y * 1000})"


SQUARE = box(0, 0, 10, 10)


class Place:
    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.inputs: dict[str, Path] = {}
        self.notes: list[str] = []
        self.used: dict[str, Any] = {}
        self.shapes: dict[str, ogr.Geometry] = {}
        self.result = folder / "result.gpkg"

    def vector(
        self, name: str, shapes: list[tuple[Any, str | None]], epsg: int = 4326, **fields: Any
    ) -> None:
        path = self.folder / f"{name}.gpkg"
        path.unlink(missing_ok=True)
        target = gdal.GetDriverByName("GPKG").Create(str(path), 0, 0, 0, gdal.GDT_Unknown)
        system, plane = (shared.coordinate_system(f"EPSG:{code}") for code in (epsg, 3035))
        layer = target.CreateLayer(name, system, ogr.wkbUnknown)
        whole = any(isinstance(label, int) for label, _ in shapes)
        layer.CreateField(ogr.FieldDefn("name", ogr.OFTInteger64 if whole else ogr.OFTString))
        for other, value in fields.items():
            kind = ogr.OFTString if isinstance(value, str) else ogr.OFTReal
            layer.CreateField(ogr.FieldDefn(other, kind))
        for label, wkt in shapes:
            feature = ogr.Feature(layer.GetLayerDefn())
            if label is not None:
                feature["name"] = label
            for other, value in fields.items():
                feature[other] = value
            if wkt:
                geometry = ogr.CreateGeometryFromWkt(wkt)
                # As the tool does: a straight line on the plane is a curve on the map.
                geometry.Segmentize(500)
                geometry.Transform(osr.CoordinateTransformation(plane, system))
                feature.SetGeometryDirectly(geometry)
            layer.CreateFeature(feature)
        target.Close()
        self.inputs[name] = path

    def nodes(self, *nodes: tuple[Any, float, float], **options: Any) -> None:
        self.vector("nodes", [(name, at(x, y)) for name, x, y in nodes], **options)

    def boundaries(self, *shapes: str, **options: Any) -> None:
        named = [(f"b{number}", shape) for number, shape in enumerate(shapes)]
        self.vector("boundaries", named, **options)

    def run(self, **params: Any) -> dict[Any, dict[str, Any]]:
        work = Path(tempfile.mkdtemp(dir=self.folder))
        self.result.unlink(missing_ok=True)
        checked = karta_tool.check_params(tool.MANIFEST, {"node_field": "name"} | params)
        job = karta_tool.Job(self.inputs, checked, work, self.result, lambda report: None)
        tool.run(job)
        karta_tool._check_reported(job.used, job.notes)
        karta_tool.check_result(tool.MANIFEST, self.result, self.inputs["nodes"])
        self.notes, self.used = job.notes, job.used
        dataset = gdal.OpenEx(str(self.result))
        back = osr.CoordinateTransformation(
            shared.coordinate_system("EPSG:4326"), shared.coordinate_system("EPSG:3035")
        )
        found = {}
        for feature in dataset.GetLayer(0):
            shape = feature.GetGeometryRef().Clone()
            assert shape.IsValid()
            shape.Transform(back)
            self.shapes[feature["name"]] = shape
            found[feature["name"]] = feature.items()
        return found

    def areas(self, **params: Any) -> dict[Any, float]:
        return {name: row["node_area_km2"] for name, row in self.run(**params).items()}


@pytest.fixture
def place(tmp_path: Path) -> Place:
    place = Place(tmp_path)
    place.boundaries(SQUARE)
    return place


def close(**wanted: float) -> Any:
    return pytest.approx(wanted, abs=1e-3)


def state(path: Path, change: str) -> None:
    """Changes what a file says about itself."""
    with contextlib.closing(sqlite3.connect(path)) as db, db:
        assert db.execute(change).rowcount == 1


def lonlat(place: Place, name: str, shapes: dict[str, str]) -> None:
    """A layer in degrees, with shapes that EPSG:3035 may not reach."""
    path = place.folder / f"{name}.gpkg"
    path.unlink(missing_ok=True)
    target = gdal.GetDriverByName("GPKG").Create(str(path), 0, 0, 0, gdal.GDT_Unknown)
    layer = target.CreateLayer(name, shared.coordinate_system("EPSG:4326"), ogr.wkbUnknown)
    layer.CreateField(ogr.FieldDefn("name", ogr.OFTString))
    for label, wkt in shapes.items():
        feature = ogr.Feature(layer.GetLayerDefn())
        feature["name"] = label
        feature.SetGeometryDirectly(ogr.CreateGeometryFromWkt(wkt))
        layer.CreateFeature(feature)
    target.Close()
    place.inputs[name] = path


def fails(place: Place, message: str, **params: Any) -> None:
    with pytest.raises(karta_tool.ToolError) as error:
        place.run(**params)
    assert message in str(error.value)
    assert len(str(error.value)) <= karta_tool.MESSAGE_LENGTH


# --- The areas ----------------------------------------------------------------------------


def test_one_node_gets_everything(place: Place) -> None:
    place.nodes(("A", 1, 1))
    assert place.areas() == close(A=100)
    assert place.notes == []


def test_two_nodes_share_a_square(place: Place) -> None:
    # The middle between 2 and 6 is 4.
    place.nodes(("A", 2, 5), ("B", 6, 5))
    assert place.areas() == close(A=40, B=60)
    assert place.shapes["A"].GetEnvelope() == pytest.approx((X, X + 4000, Y, Y + 10000), abs=0.1)


def test_two_nodes_on_a_diagonal(place: Place) -> None:
    place.nodes(("A", 3, 3), ("B", 7, 7))
    assert place.areas() == close(A=50, B=50)


def test_three_nodes_in_one_line(place: Place) -> None:
    place.nodes(("A", 1, 5), ("B", 3, 5), ("C", 9, 5))
    assert place.areas() == close(A=20, B=40, C=40)


def test_four_nodes(place: Place) -> None:
    # Lines between them at x = 4 and y = 3.
    place.nodes(("A", 1, 1), ("B", 7, 1), ("C", 1, 5), ("D", 7, 5))
    assert place.areas() == close(A=12, B=18, C=28, D=42)


def test_a_triangle(place: Place) -> None:
    # A and B part at x = 5. Between A and C the middle is (3.5, 5), and the line that parts
    # them is y = 5 - (x - 3.5) / 2.
    # At x = 0 it is at 6.75, and at x = 5 at 4.25. So A has 5 * (6.75 + 4.25) / 2 = 27.5.
    place.nodes(("A", 2, 2), ("B", 8, 2), ("C", 5, 8))
    assert place.areas() == close(A=27.5, B=27.5, C=45)


def test_an_island_goes_to_the_nearest_node(place: Place) -> None:
    island = box(12, 0, 14, 10)
    both = f"MULTIPOLYGON ({SQUARE.removeprefix('POLYGON ')}, {island.removeprefix('POLYGON ')})"
    place.boundaries(both)
    place.nodes(("A", 2, 5), ("B", 6, 5))
    assert place.areas() == close(A=40, B=80)


def test_a_hole_belongs_to_nobody(place: Place) -> None:
    hole = box(2, 2, 4, 4).removeprefix("POLYGON (")
    place.boundaries(f"{SQUARE.removesuffix(')')}, {hole}")
    place.nodes(("A", 1, 5), ("B", 9, 5))
    assert place.areas() == close(A=46, B=50)


def test_no_gaps_and_no_overlaps(place: Place) -> None:
    rng = np.random.default_rng(1)
    points = rng.random((300, 2)) * 10
    place.nodes(*((f"n{number}", x, y) for number, (x, y) in enumerate(points)))
    areas = place.areas()
    assert len(areas) == 300
    assert sum(areas.values()) == pytest.approx(100, abs=1e-4)
    union = tool._union([ogr.ForceToMultiPolygon(shape) for shape in place.shapes.values()])
    assert union.GetArea() / 1e6 == pytest.approx(100, abs=1e-4)
    # Each place in the square lies in the area of the node nearest to it.
    for x, y in rng.random((500, 2)) * 10:
        away = np.hypot(*(points - (x, y)).T)
        nearest, second = np.argsort(away)[:2]
        if away[second] - away[nearest] > 0.001:
            spot = ogr.CreateGeometryFromWkt(at(x, y))
            assert place.shapes[f"n{nearest}"].Contains(spot)


def test_the_way_the_input_is_stored_changes_nothing(place: Place) -> None:
    place.boundaries(SQUARE, epsg=3301)  # Estonia's own system.
    place.nodes(("A", 2, 5), ("B", 6, 5), epsg=3857)
    assert place.areas() == close(A=40, B=60)


def test_another_equal_area_system(place: Place) -> None:
    place.nodes(("A", 2, 5), ("B", 6, 5))
    areas = place.areas(crs="auto")
    assert areas == pytest.approx({"A": 40, "B": 60}, abs=0.05)
    assert sum(areas.values()) == pytest.approx(100, abs=0.01)
    assert place.used["crs"].startswith("+proj=laea")


@pytest.mark.parametrize(
    ("count", "radius"),
    [(16, 0.1), (24, 4.0), (60, 4.9), (84, 0.0016), (92, 0.0025), (108, 2.32), (200, 1.0)],
)
def test_nodes_on_a_circle(place: Place, count: int, radius: float) -> None:
    # GEOS can draw overlapping cells for these.
    turn = 2 * np.pi * np.arange(count) / count
    points = np.column_stack([5 + radius * np.cos(turn), 5 + radius * np.sin(turn)])
    place.nodes(*((f"n{number}", x, y) for number, (x, y) in enumerate(points)))
    areas = place.areas()
    assert len(areas) == count
    assert sum(areas.values()) == pytest.approx(100, abs=1e-4)
    # A quarter turn gives the same picture.
    for number in range(count):
        other = areas[f"n{(number + count // 4) % count}"]
        assert areas[f"n{number}"] == pytest.approx(other, abs=2e-3)


def test_a_far_node_is_only_left_out(place: Place) -> None:
    lonlat(place, "nodes", {"far": "POINT (-170 -52)", "A": "POINT (26 59)"})
    plane = osr.CoordinateTransformation(
        shared.coordinate_system("EPSG:4326"), shared.coordinate_system("EPSG:3035")
    )
    x, y, _ = plane.TransformPoint(26, 59)
    left, bottom = (x - X) / 1000 - 5, (y - Y) / 1000 - 5
    place.boundaries(box(left, bottom, left + 10, bottom + 10))
    assert place.areas() == close(A=100)
    assert place.notes[0].startswith("Outside the boundaries, so left out: far.")


# --- Boundaries ---------------------------------------------------------------------------


def test_areas_stop_at_a_boundary(place: Place) -> None:
    # Two countries of 5 by 10. The middle between the nodes is 3, but the border is at 5.
    place.boundaries(box(0, 0, 5, 10), box(5, 0, 10, 10))
    place.nodes(("A", 0.5, 5), ("B", 5.5, 5))
    assert place.areas() == close(A=50, B=50)
    assert place.notes == []


def test_areas_may_cross_a_boundary(place: Place) -> None:
    place.boundaries(box(0, 0, 5, 10), box(5, 0, 10, 10))
    place.nodes(("A", 0.5, 5), ("B", 5.5, 5))
    assert place.areas(cross_boundaries=True) == close(A=30, B=70)


def test_a_boundary_without_a_node(place: Place) -> None:
    place.boundaries(box(0, 0, 5, 10), box(5, 0, 10, 10), box(10, 0, 12, 10))
    place.nodes(("A", 2, 5))
    assert place.areas() == close(A=50)
    assert "2 of the 3 polygons have no node. Their 70.0 km²" in place.notes[0]
    assert place.areas(cross_boundaries=True) == close(A=120)
    assert place.notes == []


def test_a_node_on_the_border_of_two(place: Place) -> None:
    place.boundaries(box(0, 0, 5, 10), box(5, 0, 10, 10))
    place.nodes(("A", 5, 5), ("B", 2, 5), ("C", 8, 5))
    areas = place.areas()
    assert sum(areas.values()) == pytest.approx(100, abs=1e-3)
    assert sorted(areas.values()) == pytest.approx([15, 35, 50], abs=1e-3)


def test_overlapping_boundaries(place: Place) -> None:
    place.boundaries(box(0, 0, 6, 10), box(5, 0, 10, 10))
    place.nodes(("A", 2, 5), ("B", 8, 5))
    fails(place, "The boundaries overlap by 10.0 km²")
    # As one piece of land nothing is counted twice.
    assert place.areas(cross_boundaries=True) == close(A=50, B=50)


@pytest.mark.parametrize("turned", [False, True])
def test_an_enclave_that_is_not_cut_out(place: Place, turned: bool) -> None:
    shapes = [box(0, 0, 100, 100), box(50, 50, 50.7, 50.7)]
    place.boundaries(*(reversed(shapes) if turned else shapes))
    place.nodes(("around", 20, 50), ("enclave", 50.3, 50.3))
    assert place.areas() == close(around=10000, enclave=0.49)
    assert place.notes == ["The boundaries overlap by 0.49 km². That land can be in two areas."]


def test_what_a_file_says_about_its_extent_is_not_trusted(place: Place) -> None:
    place.nodes(("A", 2, 5), ("B", 6, 5))
    wanted = place.areas(crs="auto")
    system = place.used["crs"]
    state(
        place.inputs["boundaries"],
        "UPDATE gpkg_contents SET min_x = -60, min_y = 0, max_x = 60, max_y = 60",
    )
    assert place.areas(crs="auto") == wanted
    assert place.used["crs"] == system
    assert re.search(r"lat_0=5\d", system)


def test_many_boundaries_need_little_memory(place: Place, tmp_path: Path) -> None:
    # Each polygon is drawn on its own. What that needs must be given back.
    squares = [(x, y) for x in range(20) for y in range(20)]
    place.boundaries(*(box(x, y, x + 1, y + 1) for x, y in squares))
    place.nodes(*((f"{x} {y} {n}", x + n, y + 0.5) for x, y in squares for n in (0.25, 0.75)))
    (tmp_path / "p.json").write_text(json.dumps({"node_field": "name"}))
    files = [f"--input={name}={path}" for name, path in place.inputs.items()]
    program = (
        "import resource, runpy, sys; sys.argv = sys.argv[1:];\n"
        "try: runpy.run_path(sys.argv[0], run_name='__main__')\n"
        "finally: print(max(resource.getrusage(who).ru_maxrss for who in"
        " (resource.RUSAGE_SELF, resource.RUSAGE_CHILDREN)), file=sys.stderr)"
    )
    command = [sys.executable, "-c", program, str(HERE / "tool.py"), "run", *files]
    done = subprocess.run(  # noqa: S603
        [*command, "--params", "p.json", "--out", "r.gpkg"],
        cwd=tmp_path,
        env=os.environ | {"PYTHONPATH": str(HERE.parent)},
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0, done.stdout + done.stderr
    assert int(done.stderr.split()[-1]) < 400_000  # kB. It was over 1 GB.
    dataset = gdal.OpenEx(str(tmp_path / "r.gpkg"))
    found = [feature["node_area_km2"] for feature in dataset.GetLayer(0)]
    assert found == pytest.approx([0.5] * 800, abs=1e-5)


def test_a_small_overlap_is_said(place: Place) -> None:
    place.boundaries(box(0, 0, 50.002, 100), box(50, 0, 100, 100))
    place.nodes(("A", 20, 5), ("B", 80, 5))
    place.run()
    assert place.notes == ["The boundaries overlap by 0.20 km². That land can be in two areas."]


# --- Nodes --------------------------------------------------------------------------------


def test_nodes_in_one_place(place: Place) -> None:
    place.nodes(("A 380", 2, 5), ("A 110", 2, 5), ("B", 6, 5))
    found = place.run()
    assert {name: row["node_area_km2"] for name, row in found.items()} == pytest.approx(
        {"A 380": 40, "B": 60}, abs=1e-3
    )
    assert {name: row["nodes_here"] for name, row in found.items()} == {"A 380": 2, "B": 1}
    assert len(place.notes) == 1
    assert "without an area of their own: A 110." in place.notes[0]


def test_a_node_outside_is_left_out(place: Place) -> None:
    place.nodes(("A", 2, 5), ("B", 6, 5), ("far", 10.1, 5))
    assert place.areas() == close(A=40, B=60)
    assert len(place.notes) == 1
    assert place.notes[0].startswith("Outside the boundaries, so left out: far.")


def test_a_node_at_the_edge_is_inside(place: Place) -> None:
    place.nodes(("A", 0, 5), ("B", 10.0005, 5))
    assert place.areas() == pytest.approx({"A": 50, "B": 50}, abs=0.01)
    assert place.notes == []


def test_a_node_without_a_point(place: Place) -> None:
    place.vector("nodes", [("A", at(1, 1)), ("B", None), ("C", "POINT EMPTY")])
    assert place.areas() == close(A=100)
    assert place.notes == ["2 node(s) have no point, so they were left out."]
    assert place.used["nodes"] == 3


def test_fields_are_kept(place: Place) -> None:
    place.nodes(("A", 2, 5), ("B", 6, 5), voltage=380.0, operator="grid", node_area_km2=7.0)
    found = place.run()
    assert found["A"]["voltage"] == 380
    assert found["A"]["operator"] == "grid"
    assert found["A"]["node_area_km2"] == pytest.approx(40, abs=1e-3)
    assert place.notes == ["The nodes had these fields already; they were replaced: node_area_km2."]


def test_fields_named_like_the_columns_of_the_result(place: Place) -> None:
    place.nodes(("A", 2, 5), ("B", 6, 5), karta_fid="x", karta_geom="y")
    found = place.run()
    assert (found["A"]["karta_fid"], found["A"]["karta_geom"]) == ("x", "y")
    assert found["A"]["node_area_km2"] == pytest.approx(40, abs=1e-3)


def test_whole_numbers_as_names(place: Place) -> None:
    place.nodes((7, 2, 5), (8, 6, 5))
    assert place.areas() == pytest.approx({7: 40, 8: 60}, abs=1e-3)


def test_a_multipoint_of_one(place: Place) -> None:
    many = f"MULTIPOINT ({X + 2000} {Y + 5000})"
    place.vector("nodes", [("A", many), ("B", at(6, 5))])
    assert place.areas() == close(A=40, B=60)


def test_used(place: Place) -> None:
    place.nodes(("A", 2, 5), ("B", 6, 5), ("C", 6, 5), ("D", 20, 5))
    place.run()
    assert place.used == {
        "node_field": "name",
        "cross_boundaries": False,
        "crs": "EPSG:3035",
        "nodes": 4,
        "areas": 2,
    }


# --- What is refused ----------------------------------------------------------------------


def test_bad_nodes(place: Place) -> None:
    place.nodes(("A", 2, 5), ("A", 6, 5))
    fails(place, "The name A stands for nodes in different places.")
    place.nodes(("A", 2, 5), (None, 6, 5))
    fails(place, "has nothing in the field name")
    place.nodes(("A", 2, 5), ("  ", 6, 5))
    fails(place, "has nothing in the field name")
    fails(place, "The nodes have no field other.", node_field="other")
    place.vector("nodes", [("A", None)])
    fails(place, "There are no nodes with a point.")
    place.vector("nodes", [])
    fails(place, "There are no nodes with a point.")
    place.nodes(("A", 20, 5))
    fails(place, "No node lies within the boundaries.")
    place.vector("nodes", [("A", box(1, 1, 2, 2))])
    fails(place, "Each node must be one point, but one is a POLYGON")
    place.vector("nodes", [("A", f"MULTIPOINT ({X} {Y}, {X + 1} {Y})")])
    fails(place, "Each node must be one point, but one is a MULTIPOINT with 2 part(s).")


def test_too_many_nodes(place: Place, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tool, "MAX_NODES", 1)
    place.nodes(("A", 2, 5), ("B", 6, 5))
    state(place.inputs["nodes"], "UPDATE gpkg_ogr_contents SET feature_count = 1")
    fails(place, "There are more than 1 nodes.")


def test_bad_boundaries(place: Place) -> None:
    place.nodes(("A", 2, 5))
    place.vector("boundaries", [("b", None)])
    fails(place, "The boundaries have no shapes.")
    place.vector("boundaries", [("b", f"LINESTRING ({X} {Y}, {X + 1} {Y})")])
    fails(place, "The boundaries must be polygons")
    place.boundaries(SQUARE)
    fails(place, "isn't equal-area", crs="EPSG:3857")


def test_a_place_too_far_from_the_system(place: Place) -> None:
    lonlat(place, "boundaries", {"b": "POLYGON ((100 0, 101 0, 101 1, 100 1, 100 0))"})
    place.nodes(("A", 2, 5))
    fails(place, "Write auto as the coordinate system.")


def test_a_place_that_the_system_does_not_reach(place: Place) -> None:
    square = "POLYGON ((-171 -53, -169 -53, -169 -51, -171 -51, -171 -53))"
    lonlat(place, "boundaries", {"b": square})
    place.nodes(("A", 2, 5))
    with pytest.raises(karta_tool.ToolError):
        place.run()


@pytest.mark.parametrize("east", [180, 182])
def test_where_east_meets_west(place: Place, east: int) -> None:
    square = f"POLYGON ((177 -19, {east} -19, {east} -16, 177 -16, 177 -19))"
    lonlat(place, "boundaries", {"b": square})
    lonlat(place, "nodes", {"A": "POINT (178 -17)", "B": "POINT (179.8 -17)"})
    fails(place, "cross the line of 180 degrees", crs="auto")


def test_names_that_the_result_would_replace(place: Place) -> None:
    place.nodes(("A", 2, 5), ("B", 6, 5), nodes_here="x")
    fails(place, "has a field nodes_here of its own", node_field="nodes_here")


# --- With the other tool, and as a program ------------------------------------------------


def test_the_areas_are_regions_of_available_land(place: Place, tmp_path: Path) -> None:
    # West of x = 5 is cropland, the rest is water. A has the 4 km in the west.
    place.nodes(("A", 2, 5), ("B", 6, 5))
    place.run()
    land = load("available_land_for_areas", HERE.parent / "available-land" / "tool.py")
    raster = gdal.GetDriverByName("GTiff").Create(str(tmp_path / "land.tif"), 100, 100, 1)
    raster.SetGeoTransform((X, 100, 0, Y + 10000, 0, -100))
    raster.SetSpatialRef(shared.coordinate_system("EPSG:3035"))
    classes = np.full((100, 100), 80)
    classes[:, :50] = 40
    raster.GetRasterBand(1).WriteArray(classes)
    raster.Close()
    params = {"technology": "onshore_wind", "region_field": "name"}
    result = tmp_path / "land.gpkg"
    job = karta_tool.Job(
        {"regions": place.result, "landcover": tmp_path / "land.tif"},
        karta_tool.check_params(land.MANIFEST, params),
        Path(tempfile.mkdtemp(dir=tmp_path)),
        result,
        lambda report: None,
    )
    land.run(job)
    dataset = gdal.OpenEx(str(result))
    found = {feature["name"]: feature.items() for feature in dataset.GetLayer(0)}
    assert found["A"]["available_km2"] == pytest.approx(40, abs=1e-6)
    assert found["B"]["available_km2"] == pytest.approx(10, abs=1e-6)
    assert found["A"]["nodes_here"] == 1
    # Karta refuses a tool that adds a field that is there already.
    ours = {field["name"] for field in tool.MANIFEST["output"]["fields"]}
    theirs = {field["name"] for field in land.MANIFEST["output"]["fields"]}
    assert not ours & theirs
    assert found["A"]["node_area_km2"] == pytest.approx(40, abs=1e-3)
    assert found["A"]["area_km2"] == pytest.approx(40, abs=1e-3)


def test_the_command_line(place: Place, tmp_path: Path) -> None:
    place.nodes(("A", 2, 5), ("B", 6, 5))
    (tmp_path / "p.json").write_text(json.dumps({"node_field": "name"}))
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


def test_the_tools_have_one_version() -> None:
    land = load("available_land_version", HERE.parent / "available-land" / "tool.py")
    assert tool.MANIFEST["version"] == land.MANIFEST["version"]
