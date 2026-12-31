# SPDX-License-Identifier: MIT
"""The area around each node of a grid (a custom tool, experimental).

Gives each node all the land that is nearer to it than to any other node (Voronoi), cut at the
boundaries. README.md describes the method, how it differs from PyPSA's, and what the result
can't say.
"""

from __future__ import annotations

import math
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
from osgeo import gdal, ogr, osr

import karta_tool
from shared import (
    MAX_STRETCH,
    coordinate_system,
    create_result,
    equal_area_system,
    fail,
    listed,
    lonlat_extent,
    named,
    open_file,
    prepare_gdal,
    repaired,
    stretch,
    to_plane,
)

MANIFEST: dict[str, Any] = {
    "contract": 1,
    "name": "node-areas",
    "version": "0.2.0",
    "title": "Areas around the nodes of a grid",
    "description": (
        "The land that is nearer to each node, such as a substation, than to any other. Use the"
        " result as the regions of available-land. The nearest node isn't always the one that a"
        " park would connect to."
    ),
    "inputs": [
        {
            "name": "nodes",
            "kind": "vector",
            "geometry": "point",
            "title": "Nodes",
            "description": "The nodes of the grid, such as substations.",
        },
        {
            "name": "boundaries",
            "kind": "vector",
            "geometry": "polygon",
            "title": "Boundaries",
            "description": "The land to divide, such as a country.",
        },
    ],
    "params": {
        "type": "object",
        "additionalProperties": False,
        "required": ["node_field"],
        "properties": {
            "node_field": {
                "type": "string",
                "title": "Field that names a node",
                "description": "A name may not stand for nodes in different places.",
                "x-karta-field": {"input": "nodes", "types": ["text", "integer"]},
            },
            # PyPSA-Eur divides each country, or each administrative region, on its own
            # (scripts/base_network.py of v2026.11.1, read on 2026-12-31).
            "cross_boundaries": {
                "type": "boolean",
                "default": False,
                "title": "Areas may cross boundaries",
                "description": (
                    "No: each polygon is divided on its own, among the nodes in it. That is right"
                    " for countries. Yes: all polygons are one piece of land, which is usually"
                    " right for provinces."
                ),
            },
            "crs": {
                "type": "string",
                "maxLength": 20,
                "default": "EPSG:3035",
                "title": "Equal-area coordinate system",
                "description": (
                    "EPSG:3035 is for Europe. Elsewhere write auto, for one centred on the"
                    " boundaries, or the code of your country's equal-area system."
                ),
            },
        },
    },
    "output": {
        "geometry": "polygon",
        "keepsFieldsOf": "nodes",
        "fields": [
            {"name": "node_area_km2", "type": "number", "title": "Area (km²)"},
            {"name": "nodes_here", "type": "number", "title": "Nodes in this place"},
        ],
    },
}

MAX_NODES = 100_000
"""More than any grid of substations has. The nodes are in memory at once."""
AT_THE_EDGE = 1.0
"""Metres: a node so close to a polygon is in it. A node on a border can fall beside it when
the coordinates are converted."""
SAME_PLACE = 0.001
"""Metres."""
MAX_OVERLAP = 1e-4
"""Of all the land: how much the polygons may overlap. Borders that were drawn twice do so a
little."""
PIECE = 5000.0
"""Metres. A straight line on the plane is a curve on the map, so lines get a point this often."""


@dataclass
class Place:
    """One point with one or more nodes."""

    x: float
    y: float
    feature: int
    """Of the first node here. The result has its fields."""
    names: list[str] = field(default_factory=list)


# --- Reading ------------------------------------------------------------------------------


def _point(geometry: ogr.Geometry | None) -> ogr.Geometry | None:
    if geometry is None or geometry.IsEmpty():
        return None
    kind = ogr.GT_Flatten(geometry.GetGeometryType())
    if kind == ogr.wkbMultiPoint and geometry.GetGeometryCount() == 1:
        return geometry.GetGeometryRef(0)
    if kind != ogr.wkbPoint:
        raise fail(
            f"Each node must be one point, but one is a {geometry.GetGeometryName()} with"
            f" {max(geometry.GetGeometryCount(), 1)} part(s)."
        )
    return geometry


def _read_nodes(
    layer: ogr.Layer, name_field: str, system: osr.SpatialReference
) -> tuple[list[Place], int]:
    """The places on the plane, and how many nodes have no point."""
    index = layer.GetLayerDefn().GetFieldIndex(name_field)
    if index < 0:
        raise fail(f"The nodes have no field {name_field}.")
    added = [field["name"] for field in MANIFEST["output"]["fields"]]
    if name_field.lower() in added:
        raise fail(
            f"The result has a field {name_field} of its own, which would replace the names."
            " Rename that field of the nodes, or choose another."
        )
    from_system = layer.GetSpatialRef()
    if from_system is None:
        raise fail("The nodes have no coordinate system.")
    from_system = from_system.Clone()
    from_system.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    transform = osr.CoordinateTransformation(from_system, system)
    places: dict[tuple[float, float], Place] = {}
    seen: dict[str, tuple[float, float]] = {}
    without = 0
    # Counted, because the number that a file states can be wrong.
    for number, feature in enumerate(layer):
        if number == MAX_NODES:
            raise fail(
                f"There are more than {MAX_NODES:,} nodes. Leave out those of low voltage, or"
                " split the area."
            )
        point = _point(feature.GetGeometryRef())
        if point is None:
            without += 1
            continue
        name = feature.GetFieldAsString(index).strip()
        if not name:
            raise fail(
                f"A node (feature {feature.GetFID()}) has nothing in the field {name_field}. Each"
                " node needs a name, or its area can't be told apart."
            )
        try:
            x, y, _ = transform.TransformPoint(point.GetX(), point.GetY())
        except RuntimeError:
            x = y = math.inf
        if math.isfinite(x) and math.isfinite(y):
            where = round(x / SAME_PLACE), round(y / SAME_PLACE)
        else:
            # Too far away for the plane, so outside the boundaries.
            x = y = math.inf
            where = point.GetX(), point.GetY()
        if seen.setdefault(name, where) != where:
            raise fail(
                f"The name {name[:40]} stands for nodes in different places. Choose a field in"
                " which each place has a name of its own."
            )
        place = places.setdefault(where, Place(x, y, feature.GetFID()))
        place.names.append(name)
    if not places:
        raise fail("There are no nodes with a point.")
    return list(places.values()), without


def _union(shapes: list[ogr.Geometry]) -> ogr.Geometry:
    together = ogr.Geometry(ogr.wkbMultiPolygon)
    for shape in shapes:
        for part in shape:
            together.AddGeometry(part)
    return ogr.ForceToMultiPolygon(together.UnaryUnion())


def _read_boundaries(
    path: Path, plane: gdal.Dataset, system: osr.SpatialReference, cross: bool
) -> tuple[list[ogr.Geometry], float]:
    """The pieces of land to divide, and by how many square metres they overlap."""
    layer = to_plane(path, "boundaries", plane, "boundaries", system)
    shapes = [feature.GetGeometryRef().Clone() for feature in layer]
    if not shapes:
        raise fail("The boundaries have no shapes.")
    if len(shapes) == 1:
        return shapes, 0.0
    union = _union(shapes)
    if cross:
        return [union], 0.0
    overlap = max(sum(shape.GetArea() for shape in shapes) - union.GetArea(), 0.0)
    if overlap > MAX_OVERLAP * union.GetArea():
        raise fail(
            f"The boundaries overlap by {overlap / 1e6:,.1f} km², so that land would be counted"
            " twice. Repair them, or let areas cross boundaries."
        )
    return shapes, overlap


# --- Dividing -----------------------------------------------------------------------------


def _assign(places: list[Place], pieces: list[ogr.Geometry]) -> np.ndarray:
    """For each place the number of its piece of land; -1 is outside all of them."""
    x = np.array([place.x for place in places])
    y = np.array([place.y for place in places])
    found = np.full(len(places), -1)
    distance = np.full(len(places), np.inf)
    # The smallest first: a node in an enclave that isn't cut out of its surroundings is in both.
    for number in sorted(range(len(pieces)), key=lambda number: pieces[number].GetArea()):
        piece = pieces[number]
        west, east, south, north = piece.GetEnvelope()
        near = (x >= west - AT_THE_EDGE) & (x <= east + AT_THE_EDGE)
        near &= (y >= south - AT_THE_EDGE) & (y <= north + AT_THE_EDGE)
        prepared = piece.CreatePreparedGeometry()
        for index in np.flatnonzero(near & (distance > 0)):
            point = _as_point(x[index], y[index])
            if prepared.Intersects(point):
                away = 0.0
            else:
                away = piece.Distance(point)
            if away <= AT_THE_EDGE and away < distance[index]:
                found[index], distance[index] = number, away
    return found


def _as_point(x: float, y: float) -> ogr.Geometry:
    point = ogr.Geometry(ogr.wkbPoint)
    point.AddPoint_2D(float(x), float(y))
    return point


def _cells(points: np.ndarray, piece: ogr.Geometry) -> Iterator[tuple[int, ogr.Geometry]]:
    """The part of the plane nearest to each point, as far as the piece of land can reach."""
    if len(points) == 1:
        yield 0, piece
        return
    west, east, south, north = piece.GetEnvelope()
    west, south = min(west, points[:, 0].min()), min(south, points[:, 1].min())
    east, north = max(east, points[:, 0].max()), max(north, points[:, 1].max())
    middle = np.array([(west + east) / 2, (south + north) / 2])
    size = math.hypot(east - west, north - south)
    # Four more points, so far away that no land is nearest to them: everything is at most
    # `size` from a real point, and at least 9 times that from these. With them, two points or
    # points in one line work like any others.
    far = 10 * size * np.array([(-1, 0), (1, 0), (0, -1), (0, 1)])
    # From the middle, because small numbers are more exact.
    every = np.vstack([points - middle, far])
    # Points on one circle can break the drawing: its cells then overlap. Moving the points by
    # less than a centimetre, always in the same way, is enough to draw them.
    random = np.random.default_rng(0)
    for shift in (0, 0.0001, 0.001, 0.005):
        moved = every + shift * random.uniform(-1, 1, every.shape)
        cells = _diagram(moved)
        if cells:
            break
    else:
        raise RuntimeError("the nodes lie in a way that this tool can't handle")
    # The cells come in an order of their own. The point nearest to a place inside a cell is
    # the cell's, and it lies within the cell's extent.
    order = np.argsort(moved[:, 0])
    ordered = moved[order]
    for cell in cells:
        west, east, south, north = cell.GetEnvelope()
        first = np.searchsorted(ordered[:, 0], west - 1)
        last = np.searchsorted(ordered[:, 0], east + 1)
        inside = cell.Centroid()
        away = np.hypot(
            ordered[first:last, 0] - inside.GetX(), ordered[first:last, 1] - inside.GetY()
        )
        index = int(order[first + int(away.argmin())])
        if index < len(points):
            yield index, _moved(cell, *middle)


def _diagram(every: np.ndarray) -> list[ogr.Geometry]:
    """The cells of all points; none if they are wrong."""
    many = ogr.Geometry(ogr.wkbMultiPoint)
    for x, y in every:
        many.AddGeometry(_as_point(x, y))
    memory = gdal.GetDriverByName("MEM").Create("", 0, 0, 0, gdal.GDT_Unknown)
    layer = memory.CreateLayer("points", None, ogr.wkbMultiPoint)
    feature = ogr.Feature(layer.GetLayerDefn())
    feature.SetGeometryDirectly(many)
    layer.CreateFeature(feature)
    answer = memory.ExecuteSQL("SELECT ST_VoronojDiagram(geometry) FROM points", dialect="SQLITE")
    row = answer.GetNextFeature()
    diagram = row.GetGeometryRef() if row is not None else None
    cells = [cell.Clone() for cell in diagram] if diagram is not None else []
    # Not released on its own: with many polygons that filled the memory.
    del diagram, row
    memory.ReleaseResultSet(answer)
    if len(cells) != len(every):
        return []
    extents = np.array([cell.GetEnvelope() for cell in cells])
    width = extents[:, 1].max() - extents[:, 0].min()
    height = extents[:, 3].max() - extents[:, 2].min()
    whole = abs(sum(cell.GetArea() for cell in cells) / (width * height) - 1) < 1e-9
    # Of a cell that crosses itself the parts can cancel out, so the sum alone doesn't show it.
    with gdal.quiet_errors():
        return cells if whole and all(cell.IsValid() for cell in cells) else []


def _moved(cell: ogr.Geometry, dx: float, dy: float) -> ogr.Geometry:
    """A cell is convex, so it is the hull of its corners. That is valid even where corners less
    than a nanometre apart change their order when the coordinates are rounded."""
    corners = ogr.Geometry(ogr.wkbMultiPoint)
    for x, y, *_ in cell.GetGeometryRef(0).GetPoints():
        corners.AddGeometry(_as_point(x + dx, y + dy))
    return corners.ConvexHull()


def _polygons(geometry: ogr.Geometry | None) -> ogr.Geometry | None:
    """Only the parts with an area. Two shapes can also share a line or a point."""
    if geometry is None or geometry.IsEmpty():
        return None
    kept = ogr.Geometry(ogr.wkbMultiPolygon)
    parts = [geometry] if geometry.GetGeometryCount() == 0 else [geometry, *geometry]
    for part in parts:
        if ogr.GT_Flatten(part.GetGeometryType()) == ogr.wkbPolygon and part.GetArea() > 0:
            kept.AddGeometry(part)
        elif ogr.GT_Flatten(part.GetGeometryType()) == ogr.wkbMultiPolygon and part is not geometry:
            for one in part:
                kept.AddGeometry(one)
    return None if kept.IsEmpty() else kept


def _divide(points: np.ndarray, piece: ogr.Geometry) -> Iterator[tuple[int, ogr.Geometry]]:
    """The land of each point. Together they are the whole piece, which is checked."""
    prepared = piece.CreatePreparedGeometry()
    total = 0.0
    for index, cell in _cells(points, piece):
        if cell is piece:
            land = piece
        else:
            cell.Segmentize(PIECE)
            land = cell if prepared.Contains(cell) else _polygons(cell.Intersection(piece))
        if land is not None:
            total += land.GetArea()
            yield index, land
    if abs(total - piece.GetArea()) > 1e-6 * piece.GetArea():
        raise RuntimeError("the areas don't add up to the land")


# --- The run ------------------------------------------------------------------------------


def run(job: karta_tool.Job) -> None:
    prepare_gdal()
    job.progress(0, "Reading the boundaries")
    extent = lonlat_extent(job.inputs["boundaries"], "boundaries")
    if extent[0] < -179.999 or extent[1] > 179.999:
        raise fail(
            "The boundaries reach or cross the line of 180 degrees, where east meets west. This"
            " tool can't draw areas there."
        )
    crs = job.params["crs"].strip()
    system = equal_area_system(crs, extent)
    off = stretch(system, extent)
    if off > MAX_STRETCH:
        raise fail(
            f"Distances are up to {off:.0%} wrong in {crs} here, so the nearest node could be"
            " another one. "
            + (
                "Split the boundaries into smaller parts."
                if crs.lower() == "auto"
                else "Write auto as the coordinate system."
            )
        )
    plane = gdal.GetDriverByName("GPKG").Create(
        str(job.folder / "plane.gpkg"), 0, 0, 0, gdal.GDT_Unknown
    )
    cross = job.params["cross_boundaries"]
    pieces, overlap = _read_boundaries(job.inputs["boundaries"], plane, system, cross)

    job.progress(0.2, "Reading the nodes")
    source = open_file(job.inputs["nodes"], "GPKG", gdal.OF_VECTOR)
    if source.GetLayerCount() != 1:
        raise fail(f"The nodes must be one layer, not {source.GetLayerCount()}.")
    nodes = source.GetLayer(0)
    places, without = _read_nodes(nodes, job.params["node_field"], system)
    piece_of = _assign(places, pieces)
    if (piece_of < 0).all():
        raise fail("No node lies within the boundaries. Are they maps of the same place?")

    target, result, _, positions, replaced = create_result(
        job.result, nodes, "node_areas", MANIFEST["output"]["fields"]
    )
    to_map = osr.CoordinateTransformation(system, coordinate_system("EPSG:4326"))
    result.StartTransaction()
    empty_land, empty_pieces, done = 0.0, 0, 0
    drawn = np.zeros(len(places), dtype=bool)
    for number, piece in enumerate(pieces):
        members = np.flatnonzero(piece_of == number)
        if not len(members):
            empty_land += piece.GetArea()
            empty_pieces += 1
            continue
        points = np.array([(places[index].x, places[index].y) for index in members])
        try:
            for index, land in _divide(points, piece):
                place = places[members[index]]
                drawn[members[index]] = True
                _write(result, nodes, positions, place, land, to_map)
                done += 1
                if done % 100 == 0:
                    job.progress(0.3 + 0.65 * done / len(places), "Drawing the areas")
        except RuntimeError as error:
            raise fail(f"The areas can't be drawn: {error}.") from None
    result.CommitTransaction()
    target.Close()

    job.used |= {
        "node_field": job.params["node_field"],
        "cross_boundaries": cross,
        "crs": crs if crs.lower() != "auto" else system.ExportToProj4(),
        "nodes": sum(len(place.names) for place in places) + without,
        "areas": int(drawn.sum()),
    }
    _say(job, places, drawn, without)
    if empty_pieces:
        job.note(
            f"{empty_pieces} of the {len(pieces)} polygons have no node. Their"
            f" {empty_land / 1e6:,.1f} km² belong to no area. If areas may cross boundaries, the"
            " nearest node gets them."
        )
    if overlap > 10_000:
        job.note(
            f"The boundaries overlap by {overlap / 1e6:,.2f} km². That land can be in two areas."
        )
    if off > 0.02:
        job.note(f"Distances are up to {off:.0%} wrong in this coordinate system.")
    if replaced:
        job.note(f"The nodes had these fields already; they were replaced: {listed(replaced)}.")


def _write(
    result: ogr.Layer,
    nodes: ogr.Layer,
    positions: list[int],
    place: Place,
    land: ogr.Geometry,
    to_map: osr.CoordinateTransformation,
) -> None:
    feature = ogr.Feature(result.GetLayerDefn())
    feature.SetFromWithMap(nodes.GetFeature(place.feature), True, positions)
    feature.SetFID(place.feature)
    feature["node_area_km2"] = land.GetArea() / 1e6
    feature["nodes_here"] = len(place.names)
    shape = land.Clone()
    shape.Transform(to_map)
    with gdal.quiet_errors():
        valid = shape.IsValid()
    if not valid:
        # Corners less than a nanometre apart can also change their order here.
        size = shape.GetArea()
        shape = _polygons(repaired(shape))
        if shape is None or abs(shape.GetArea() / size - 1) > 1e-6:
            raise RuntimeError("a shape was lost when it was converted")
    feature.SetGeometryDirectly(ogr.ForceToMultiPolygon(shape))
    result.CreateFeature(feature)


def _say(job: karta_tool.Job, places: list[Place], drawn: np.ndarray, without: int) -> None:
    """The nodes that have no area of their own."""
    if without:
        job.note(f"{without} node(s) have no point, so they were left out.")
    outside = [
        name for place, has in zip(places, drawn, strict=True) if not has for name in place.names
    ]
    if outside:
        job.note(
            f"Outside the boundaries, so left out: {named(outside)}. Their neighbours got the land"
            " that is nearest to them. If they belong inside, repair the points or the boundaries."
        )
    others = [
        name for place, has in zip(places, drawn, strict=True) if has for name in place.names[1:]
    ]
    if others:
        job.note(
            f"In the same place as another node, so without an area of their own:"
            f" {named(others)}. The area has the fields of the first node there."
        )


if __name__ == "__main__":
    karta_tool.serve(MANIFEST, run)
