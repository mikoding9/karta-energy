# SPDX-License-Identifier: MIT
"""What the energy tools share: coordinate systems, reading shapes, and making the result."""

from __future__ import annotations

import math
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import numpy as np
from osgeo import gdal, ogr, osr

import karta_tool

MAX_STRETCH = 0.10
"""How wrong distances may be on the plane before a tool refuses."""
OUTPUT_TYPES = {"text": ogr.OFTString, "number": ogr.OFTReal}


def prepare_gdal() -> None:
    gdal.UseExceptions()
    ogr.UseExceptions()
    osr.UseExceptions()
    gdal.SetConfigOption("GDAL_CACHEMAX", "128")
    # The files are the only thing to read: nothing beside them, and no network.
    gdal.SetConfigOption("GDAL_DISABLE_READDIR_ON_OPEN", "EMPTY_DIR")
    gdal.SetConfigOption("GDAL_HTTP_MAX_RETRY", "0")
    gdal.SetConfigOption("OSR_DEFAULT_AXIS_MAPPING_STRATEGY", "TRADITIONAL_GIS_ORDER")


def fail(message: str) -> karta_tool.ToolError:
    return karta_tool.ToolError(message)


# --- Coordinate systems -------------------------------------------------------------------


def coordinate_system(text: str) -> osr.SpatialReference:
    system = osr.SpatialReference()
    system.SetFromUserInput(text)
    system.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    return system


def _square(lon: float, lat: float, size: float = 0.01) -> ogr.Geometry:
    ring = ogr.Geometry(ogr.wkbLinearRing)
    for x, y in ((0, 0), (1, 0), (1, 1), (0, 1), (0, 0)):
        ring.AddPoint_2D(lon + x * size, lat + y * size)
    square = ogr.Geometry(ogr.wkbPolygon)
    square.AddGeometry(ring)
    # Straight lines between the corners are not the same lines on the plane.
    square.Segmentize(size / 20)
    return square


def equal_area_system(text: str, extent: tuple[float, float, float, float]) -> osr.SpatialReference:
    """The system for the grid. ``extent`` is that of the regions: west, east, south, north."""
    west, east, south, north = extent
    lon, lat = (west + east) / 2, (south + north) / 2
    text = text.strip()
    if text.lower() == "auto":
        return coordinate_system(
            f"+proj=laea +lat_0={lat:.4f} +lon_0={lon:.4f} +datum=WGS84 +units=m +no_defs"
        )
    if not re.fullmatch(r"(EPSG|ESRI):[0-9]{1,6}", text, re.ASCII | re.IGNORECASE):
        raise fail("The coordinate system must be a code such as EPSG:3035, or auto.")
    text = text.upper()
    try:
        system = coordinate_system(text)
    except RuntimeError:
        raise fail(f"There is no coordinate system {text}.") from None
    if not system.IsProjected() or abs(system.GetLinearUnits() - 1) > 1e-9:
        raise fail(f"{text} isn't a flat coordinate system in metres. {ADVICE}")
    # Measured, not read from its name. Several places, because a system that isn't equal-area
    # can still have the right area along a line.
    wgs84 = coordinate_system("EPSG:4326")
    transform = osr.CoordinateTransformation(wgs84, system)
    wrong = 0.0
    for dx, dy in ((0, 0), (-4, 0), (4, 0), (0, -4), (0, 4)):
        square = _square(lon + dx, min(max(lat + dy, -85.0), 85.0))
        square.AssignSpatialReference(wgs84)
        true = square.GeodesicArea()
        try:
            square.Transform(transform)
        except RuntimeError:
            continue  # Outside the system; the regions themselves are checked later.
        wrong = max(wrong, abs(square.GetArea() / true - 1))
    if not wrong < 1e-4:
        raise fail(f"{text} isn't equal-area: areas are up to {wrong:.2%} wrong here. {ADVICE}")
    return system


ADVICE = "Use EPSG:3035 for Europe, auto elsewhere, or your country's equal-area system."


def stretch(system: osr.SpatialReference, extent: tuple[float, float, float, float]) -> float:
    """How wrong a distance can be on the plane, at the worst of nine places."""
    west, east, south, north = extent
    transform = osr.CoordinateTransformation(coordinate_system("EPSG:4326"), system)
    metres = 111_320.0
    worst = 0.0
    for lon in (west, (west + east) / 2, east):
        for lat in (south, (south + north) / 2, north):
            lat = min(max(lat, -89.0), 89.0)
            step = 100 / metres
            shrink = math.cos(math.radians(lat))
            try:
                x0, y0, _ = transform.TransformPoint(lon, lat)
                x1, y1, _ = transform.TransformPoint(lon + step / shrink, lat)
                x2, y2, _ = transform.TransformPoint(lon, lat + step)
            except RuntimeError:
                raise fail(f"The coordinate system doesn't reach this place. {ADVICE}") from None
            jacobian = np.array([[x1 - x0, x2 - x0], [y1 - y0, y2 - y0]]) / 100
            large, small = np.linalg.svd(jacobian, compute_uv=False)
            # Of the shape only: the system keeps areas, so one is the other's inverse.
            worst = max(worst, math.sqrt(large / small) - 1)
    return worst


# --- Reading and writing ----------------------------------------------------------------


def open_file(path: Path, driver: str, kind: int) -> gdal.Dataset:
    try:
        return gdal.OpenEx(str(path), kind | gdal.OF_READONLY, allowed_drivers=[driver])
    except RuntimeError as error:
        raise fail(f"A file can't be read: {error}") from None


def repaired(geometry: ogr.Geometry) -> ogr.Geometry | None:
    """A valid shape of the same land. Overlapping parts count once."""
    shape = geometry.MakeValid(["METHOD=STRUCTURE", "KEEP_COLLAPSED=NO"])
    # GEOS can lose nearly all of a shape whose corners are less than a nanometre apart. The
    # other method keeps it, but makes holes of overlaps. So it is only for what was lost.
    lines = geometry.MakeValid(["METHOD=LINEWORK"])
    if lines is None or lines.GetArea() == 0:
        return shape
    if shape is not None and shape.GetArea() > 0.01 * lines.GetArea():
        return shape
    kept = ogr.Geometry(ogr.wkbMultiPolygon)
    for part in ogr.ForceToMultiPolygon(lines):
        if ogr.GT_Flatten(part.GetGeometryType()) == ogr.wkbPolygon:
            kept.AddGeometry(part)
    return kept


def clean_shape(geometry: ogr.Geometry | None, what: str, lines: bool) -> ogr.Geometry | None:
    """The valid polygons, or lines where they are allowed. Nothing for an empty geometry."""
    if geometry is None or geometry.IsEmpty():
        return None
    geometry = geometry.GetLinearGeometry()
    geometry.FlattenTo2D()
    kind = ogr.GT_Flatten(geometry.GetGeometryType())
    if lines and kind in (ogr.wkbLineString, ogr.wkbMultiLineString):
        return geometry
    if kind not in (ogr.wkbPolygon, ogr.wkbMultiPolygon):
        raise fail(
            f"The {what} must be {'lines or ' if lines else ''}polygons, but one is a"
            f" {geometry.GetGeometryName()}."
        )
    if not geometry.IsValid():
        # Overlapping parts would cancel each other out when they are drawn on the grid.
        geometry = repaired(geometry)
    return None if geometry is None or geometry.IsEmpty() else geometry


def _widened(geometry: ogr.Geometry, distance: float) -> Iterator[ogr.Geometry]:
    """Everything at most ``distance`` metres away, part by part: a layer of roads is often one
    huge shape. The arcs are lines of 3 degrees, at most 0.04 % of the distance too short."""
    single = ogr.GT_Flatten(geometry.GetGeometryType()) in (ogr.wkbPolygon, ogr.wkbLineString)
    for part in [geometry] if single else geometry:
        # The millimetre takes in a cell whose centre is at exactly the distance.
        wide = part.Buffer(distance + 0.001, 30)
        if wide is None or wide.IsEmpty():
            raise RuntimeError("no buffer")
        yield wide


def to_plane(
    source: Path,
    what: str,
    target: gdal.Dataset,
    name: str,
    system: osr.SpatialReference,
    distance: float = 0,
    lines: bool = False,
    extent: tuple[float, float, float, float] | None = None,
) -> ogr.Layer:
    """Copies the shapes of a file to a layer of polygons in the grid's system.

    Without a distance a feature keeps its id. With one, each part becomes a feature. Shapes too
    far from ``extent`` to matter are left out: west, east, south, north on the plane."""
    dataset = open_file(source, "GPKG", gdal.OF_VECTOR)
    if dataset.GetLayerCount() != 1:
        raise fail(f"The {what} must be one layer, not {dataset.GetLayerCount()}.")
    layer = dataset.GetLayer(0)
    from_system = layer.GetSpatialRef()
    if from_system is None:
        raise fail(f"The {what} have no coordinate system.")
    from_system = from_system.Clone()
    from_system.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    transform = osr.CoordinateTransformation(from_system, system)
    # A straight line of the map is a curve on the plane: 25 km off along 1000 km of a parallel.
    # Points every 5 km keep it within a metre.
    piece = 0.05 if from_system.IsGeographic() else 5000.0 / from_system.GetLinearUnits()
    copy = target.CreateLayer(name, system, ogr.wkbMultiPolygon)
    copy.StartTransaction()
    for feature in layer:
        geometry = clean_shape(feature.GetGeometryRef(), what, lines)
        if geometry is None:
            continue
        if distance == 0 and geometry.GetDimension() == 1:
            raise fail(
                f"The {what} have lines. A line has no area, so nothing would be taken out. Set"
                f" {name}_distance_m to more than 0."
            )
        geometry.Segmentize(piece)
        try:
            geometry.Transform(transform)
        except RuntimeError:
            geometry = None
        if geometry is None or not all(map(math.isfinite, geometry.GetEnvelope())):
            raise fail(f"Some of the {what} lie outside the coordinate system. {ADVICE}")
        if extent is not None and not _near(geometry, extent, distance + 1):
            continue
        if distance > 0:
            try:
                for wide in _widened(geometry, distance):
                    add_shape(copy, wide)
            except RuntimeError:
                raise fail(
                    f"The distance around one of the {what} (feature {feature.GetFID()}) can't be"
                    " drawn. Repair or remove its shape."
                ) from None
        else:
            add_shape(copy, geometry, feature.GetFID())
    copy.CommitTransaction()
    return copy


def _near(geometry: ogr.Geometry, extent: tuple[float, ...], distance: float) -> bool:
    west, east, south, north = geometry.GetEnvelope()
    return (
        west <= extent[1] + distance
        and east >= extent[0] - distance
        and south <= extent[3] + distance
        and north >= extent[2] - distance
    )


def add_shape(layer: ogr.Layer, geometry: ogr.Geometry, feature_id: int | None = None) -> None:
    feature = ogr.Feature(layer.GetLayerDefn())
    if feature_id is not None:
        feature.SetFID(feature_id)
    feature.SetGeometry(ogr.ForceToMultiPolygon(geometry.Clone()))
    layer.CreateFeature(feature)


def lonlat_extent(path: Path, what: str) -> tuple[float, float, float, float]:
    dataset = open_file(path, "GPKG", gdal.OF_VECTOR)
    layer = dataset.GetLayer(0) if dataset.GetLayerCount() else None
    # Measured, because the extent and the count that a file states can be old or wrong.
    extents, count = [], 0
    for feature in layer or ():
        count += 1
        shape = feature.GetGeometryRef()
        if shape is not None and not shape.IsEmpty():
            extents.append(shape.GetEnvelope())
    if not count:
        raise fail(f"There are no {what}.")
    system = layer.GetSpatialRef()
    if system is None:
        raise fail(f"The {what} have no coordinate system.")
    if not extents:
        raise fail(f"The {what} have no shapes.")
    every = np.array(extents)
    if not np.isfinite(every).all():
        raise fail(f"One of the {what} has a point that isn't a number.")
    west, south = map(float, every[:, [0, 2]].min(axis=0))
    east, north = map(float, every[:, [1, 3]].max(axis=0))
    if system.IsGeographic():
        return west, east, south, north
    system = system.Clone()
    system.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    transform = osr.CoordinateTransformation(system, coordinate_system("EPSG:4326"))
    west, south, east, north = transform.TransformBounds(west, south, east, north, 21)
    return west, east, south, north


def create_result(
    path: Path, source: ogr.Layer, name: str, fields: list[dict[str, Any]]
) -> tuple[gdal.Dataset, ogr.Layer, osr.CoordinateTransformation | None, list[int], list[str]]:
    """An empty result in WGS 84, with the fields of ``source`` and the tool's own.

    Gives the file, its layer, the way there from the source's system (None: it is the same),
    the place of each field of the source in the result (-1: not there), and the names of the
    fields that the tool's own replace."""
    target = gdal.GetDriverByName("GPKG").Create(str(path), 0, 0, 0, gdal.GDT_Unknown)
    wgs84 = coordinate_system("EPSG:4326")
    from_system = source.GetSpatialRef().Clone()
    from_system.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    transform = (
        None if from_system.IsSame(wgs84) else osr.CoordinateTransformation(from_system, wgs84)
    )
    # The names of the columns that aren't fields. By default they are fid and geom, which the
    # source may have as fields.
    definition = source.GetLayerDefn()
    taken = {
        definition.GetFieldDefn(n).GetName().lower() for n in range(definition.GetFieldCount())
    }
    options = []
    for option, column in (("FID", "karta_fid"), ("GEOMETRY_NAME", "karta_geom")):
        while column in taken:
            column += "_"
        options.append(f"{option}={column}")
    result = target.CreateLayer(name, wgs84, ogr.wkbMultiPolygon, options)
    added = {field["name"]: field["type"] for field in fields}
    replaced = []
    places = []
    for index in range(definition.GetFieldCount()):
        field = definition.GetFieldDefn(index)
        if field.GetName().lower() in added:
            replaced.append(field.GetName())
            places.append(-1)
        else:
            places.append(result.GetLayerDefn().GetFieldCount())
            result.CreateField(field)
    for field_name, kind in added.items():
        result.CreateField(ogr.FieldDefn(field_name, OUTPUT_TYPES[kind]))
    return target, result, transform, places, replaced


# --- Words for the notes ------------------------------------------------------------------


def listed(values: list) -> str:
    more = f" and {len(values) - 25} more" if len(values) > 25 else ""
    return ", ".join(map(str, values[:25])) + more


def named(names: list[str]) -> str:
    more = f" and {len(names) - 5} more" if len(names) > 5 else ""
    return ", ".join(name[:40] for name in names[:5]) + more
