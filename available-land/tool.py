# SPDX-License-Identifier: MIT
"""Available land and installable capacity for each region (a custom tool, experimental).

Counts the cells of a land cover map where wind or solar parks may stand: an allowed class,
far enough from settlement, not too steep, and outside the areas to keep out. README.md
describes the method, the sources of the default values, and what the result can't say.

The work goes in blocks of cells, so memory doesn't grow with the area.
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from osgeo import gdal, ogr, osr

import karta_tool

# PyPSA-Earth's defaults (config.default.yaml, renewable: onwind and solar), for the classes
# of the Copernicus Global Land Cover map.
DEFAULTS: dict[str, dict[str, Any]] = {
    "onshore_wind": {
        "mw_per_km2": 3.0,
        "classes": [20, 30, 40, 60, 100, *range(111, 117), *range(121, 127)],
        "settlement_distance_m": 1000.0,
    },
    "solar": {
        "mw_per_km2": 4.6,
        "classes": [20, 30, 40, 50, 60, 90, 100],
        "settlement_distance_m": 0.0,
    },
}

# The layers to keep out, each with a distance of its own. PyPSA-Eur and PyPSA-Earth take out
# nature without a distance (`natura`; read on 2026-12-30). They have no rule for water or roads,
# and no limit of slope for wind or solar. So the distances are 0, and the slope has no default.
KEPT_OUT = {
    "nature": "nature",
    "water": "water",
    "roads": "roads",
    "excluded_areas": "excluded areas",
}
WITH_LINES = ("water", "roads")


def _distance_param(title: str, description: str) -> dict[str, Any]:
    return {
        "type": "number",
        "minimum": 0,
        "maximum": 50000,
        "default": 0,
        "title": title,
        "description": description,
    }


CLASS = {"type": "integer", "minimum": -32768, "maximum": 65535}

MANIFEST: dict[str, Any] = {
    "contract": 1,
    "name": "available-land",
    "version": "0.2.0",
    "title": "Available land for wind or solar",
    "description": (
        "How much land in each region could hold wind or solar parks, and how many megawatts at"
        " most. A technical ceiling, not a forecast. Wind and solar can use the same land, so"
        " never add their results."
    ),
    "inputs": [
        {
            "name": "regions",
            "kind": "vector",
            "geometry": "polygon",
            "title": "Regions",
            "description": "The areas to get a number for. They may overlap.",
        },
        {
            "name": "landcover",
            "kind": "raster",
            "title": "Land cover",
            "description": "One band of whole numbers, each a class of land.",
        },
        {
            "name": "excluded_areas",
            "kind": "vector",
            "geometry": "polygon",
            "title": "Excluded areas",
            "description": (
                "Other areas where nothing may be built, such as military land. Nature has an"
                " input of its own, but may be here too."
            ),
            "required": False,
            "whenAbsent": "Such areas count as available, so the result will be too high.",
        },
        {
            "name": "nature",
            "kind": "vector",
            "geometry": "polygon",
            "title": "Nature",
            "description": "Protected areas, where nothing may be built.",
            "required": False,
            "whenAbsent": (
                "Protected areas count as available, unless they are in the excluded areas. The"
                " result will be too high."
            ),
        },
        {
            "name": "water",
            "kind": "vector",
            "title": "Water",
            "description": "Rivers and lakes, as lines or polygons. Lines need a distance.",
            "required": False,
            "whenAbsent": "Only water that the land cover shows is taken out.",
        },
        {
            "name": "roads",
            "kind": "vector",
            "title": "Roads",
            "description": "Lines or polygons. Lines need a distance.",
            "required": False,
            "whenAbsent": "Land on and beside roads counts as available.",
        },
        {
            "name": "elevation",
            "kind": "raster",
            "title": "Elevation",
            "description": (
                "One band of heights in metres, for the maximum slope. It should reach a little"
                " beyond the regions."
            ),
            "required": False,
            "whenAbsent": "Steep land counts as available, so the result will be too high.",
        },
        {
            "name": "resource",
            "kind": "raster",
            "title": "Wind or sun",
            "description": (
                "One band of values, such as average wind speed or solar output. Gives the average"
                " over the available land, in the raster's own unit. It changes no other number."
            ),
            "required": False,
            "whenAbsent": "The result says how much land there is, but not how windy or sunny.",
        },
    ],
    "params": {
        "type": "object",
        "additionalProperties": False,
        "required": ["technology", "region_field"],
        "properties": {
            "technology": {
                "type": "string",
                "enum": ["onshore_wind", "solar"],
                "title": "Technology",
                "description": "Chooses the values of the fields below that you leave empty.",
            },
            "region_field": {
                "type": "string",
                "title": "Field that names a region",
                "description": "Used in the notes on the result.",
                "x-karta-field": {"input": "regions", "types": ["text", "integer"]},
            },
            "mw_per_km2": {
                "type": "number",
                "exclusiveMinimum": 0,
                "maximum": 1000,
                "title": "Megawatts per km²",
                "description": "Empty: 3 for wind, 4.6 for solar (PyPSA-Earth).",
            },
            "classes": {
                "type": "array",
                "items": CLASS,
                "minItems": 1,
                "maxItems": 100,
                "uniqueItems": True,
                "title": "Allowed land cover classes",
                "description": (
                    "Empty: PyPSA-Earth's lists, for the Copernicus Global Land Cover map. Another"
                    " map has other numbers: then fill in this and the settlement classes."
                ),
            },
            "settlement_distance_m": {
                "type": "number",
                "minimum": 0,
                "maximum": 50000,
                "title": "Distance to settlement, in metres",
                "description": "Empty: 1000 for wind, none for solar.",
            },
            "settlement_classes": {
                "type": "array",
                "items": CLASS,
                "minItems": 1,
                "maxItems": 100,
                "uniqueItems": True,
                "default": [50],
                "title": "Settlement classes",
                "description": "What the distance is measured from. 50 is built-up in Copernicus.",
            },
            "unknown_classes": {
                "type": "array",
                "items": CLASS,
                "maxItems": 100,
                "uniqueItems": True,
                "default": [0],
                "title": "Classes that mean unknown",
                "description": "Beside the raster's own nodata value. They count as unavailable.",
            },
            "max_slope_pct": {
                "type": "number",
                "minimum": 0,
                "maximum": 1000,
                "title": "Maximum slope, in percent",
                "description": (
                    "Needed with an elevation raster, and only then. 100 % is 45 degrees. There is"
                    " no default, because published limits differ widely."
                ),
            },
            "nature_distance_m": _distance_param(
                "Distance to nature, in metres", "0 takes out only the areas themselves."
            ),
            "water_distance_m": _distance_param(
                "Distance to water, in metres",
                "0 takes out only the areas themselves. Lines need more than 0.",
            ),
            "roads_distance_m": _distance_param(
                "Distance to roads, in metres",
                "0 takes out only the areas themselves. Lines need more than 0.",
            ),
            "excluded_areas_distance_m": _distance_param(
                "Distance to excluded areas, in metres", "0 takes out only the areas themselves."
            ),
            "cell_m": {
                "type": "number",
                "minimum": 10,
                "maximum": 1000,
                "default": 100,
                "title": "Cell size, in metres",
            },
            "crs": {
                "type": "string",
                "maxLength": 20,
                "default": "EPSG:3035",
                "title": "Equal-area coordinate system",
                "description": (
                    "EPSG:3035 is for Europe. Elsewhere write auto, for one centred on the regions,"
                    " or the code of your country's equal-area system."
                ),
            },
        },
    },
    "output": {
        "geometry": "polygon",
        "keepsFieldsOf": "regions",
        "fields": [
            {"name": "area_km2", "type": "number", "title": "Area (km²)"},
            {"name": "available_km2", "type": "number", "title": "Available land (km²)"},
            {"name": "available_pct", "type": "number", "title": "Available land (%)"},
            {"name": "unknown_pct", "type": "number", "title": "Unknown land cover (%)"},
            {"name": "unknown_slope_pct", "type": "number", "title": "Unknown slope (%)"},
            {"name": "resource_mean", "type": "number", "title": "Average wind or sun"},
            {
                "name": "unknown_resource_pct",
                "type": "number",
                "title": "Available land without a wind or sun value (%)",
            },
            {"name": "p_nom_max_mw", "type": "number", "title": "Installable at most (MW)"},
            {"name": "technology", "type": "text", "title": "Technology"},
            {"name": "mw_per_km2", "type": "number", "title": "Megawatts per km²"},
        ],
    },
}

BLOCK = 2048
"""Cells along one side of a block."""
MAX_CELLS = 1_000_000_000
"""Of the blocks that touch a region."""
MAX_REACH = 1000
"""Cells: the farthest a settlement can reach. More makes a block mostly its own margin."""
MAX_STRETCH = 0.10
"""How wrong distances may be on the plane before the tool refuses."""
UNKNOWN = -(2**31)
"""Nodata of the land cover on the grid: no class of the manifest can have it."""
STRIP = 256
"""Rows of a block whose slope is worked out at once."""
WHOLE_NUMBERS = (
    gdal.GDT_Byte,
    gdal.GDT_Int8,
    gdal.GDT_UInt16,
    gdal.GDT_Int16,
    gdal.GDT_UInt32,
    gdal.GDT_Int32,
)
OUTPUT_TYPES = {"text": ogr.OFTString, "number": ogr.OFTReal}


def fail(message: str) -> karta_tool.ToolError:
    return karta_tool.ToolError(message)


# --- Coordinate systems -------------------------------------------------------------------


def _system(text: str) -> osr.SpatialReference:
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
        return _system(
            f"+proj=laea +lat_0={lat:.4f} +lon_0={lon:.4f} +datum=WGS84 +units=m +no_defs"
        )
    if not re.fullmatch(r"(EPSG|ESRI):[0-9]{1,6}", text, re.ASCII | re.IGNORECASE):
        raise fail("The coordinate system must be a code such as EPSG:3035, or auto.")
    text = text.upper()
    try:
        system = _system(text)
    except RuntimeError:
        raise fail(f"There is no coordinate system {text}.") from None
    if not system.IsProjected() or abs(system.GetLinearUnits() - 1) > 1e-9:
        raise fail(f"{text} isn't a flat coordinate system in metres. {ADVICE}")
    # Measured, not read from its name. Several places, because a system that isn't equal-area
    # can still have the right area along a line.
    wgs84 = _system("EPSG:4326")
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
    transform = osr.CoordinateTransformation(_system("EPSG:4326"), system)
    metres = 111_320.0
    worst = 0.0
    for lon in (west, (west + east) / 2, east):
        for lat in (south, (south + north) / 2, north):
            lat = min(max(lat, -89.0), 89.0)
            step = 100 / metres
            shrink = math.cos(math.radians(lat))
            x0, y0, _ = transform.TransformPoint(lon, lat)
            x1, y1, _ = transform.TransformPoint(lon + step / shrink, lat)
            x2, y2, _ = transform.TransformPoint(lon, lat + step)
            jacobian = np.array([[x1 - x0, x2 - x0], [y1 - y0, y2 - y0]]) / 100
            large, small = np.linalg.svd(jacobian, compute_uv=False)
            # Of the shape only: the system keeps areas, so one is the other's inverse.
            worst = max(worst, math.sqrt(large / small) - 1)
    return worst


# --- Reading ------------------------------------------------------------------------------


def _open(path: Path, driver: str, kind: int) -> gdal.Dataset:
    try:
        return gdal.OpenEx(str(path), kind | gdal.OF_READONLY, allowed_drivers=[driver])
    except RuntimeError as error:
        raise fail(f"A file can't be read: {error}") from None


def _shape(geometry: ogr.Geometry | None, what: str, lines: bool) -> ogr.Geometry | None:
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
        geometry = geometry.MakeValid(["METHOD=STRUCTURE", "KEEP_COLLAPSED=NO"])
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


def _to_plane(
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
    dataset = _open(source, "GPKG", gdal.OF_VECTOR)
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
        geometry = _shape(feature.GetGeometryRef(), what, lines)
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
                    _add(copy, wide)
            except RuntimeError:
                raise fail(
                    f"The distance around one of the {what} (feature {feature.GetFID()}) can't be"
                    " drawn. Repair or remove its shape."
                ) from None
        else:
            _add(copy, geometry, feature.GetFID())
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


def _add(layer: ogr.Layer, geometry: ogr.Geometry, feature_id: int | None = None) -> None:
    feature = ogr.Feature(layer.GetLayerDefn())
    if feature_id is not None:
        feature.SetFID(feature_id)
    feature.SetGeometry(ogr.ForceToMultiPolygon(geometry.Clone()))
    layer.CreateFeature(feature)


def _lonlat_extent(path: Path) -> tuple[float, float, float, float]:
    dataset = _open(path, "GPKG", gdal.OF_VECTOR)
    layer = dataset.GetLayer(0) if dataset.GetLayerCount() else None
    if layer is None or layer.GetFeatureCount() == 0:
        raise fail("There are no regions.")
    system = layer.GetSpatialRef()
    if system is None:
        raise fail("The regions have no coordinate system.")
    extent = layer.GetExtent(can_return_null=True)
    if extent is None:
        raise fail("The regions have no shapes.")
    west, east, south, north = extent
    if system.IsGeographic():
        return west, east, south, north
    system = system.Clone()
    system.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    transform = osr.CoordinateTransformation(system, _system("EPSG:4326"))
    west, south, east, north = transform.TransformBounds(west, south, east, north, 21)
    return west, east, south, north


def _landcover(path: Path) -> gdal.Dataset:
    raster = _open(path, "GTiff", gdal.OF_RASTER)
    if raster.RasterCount != 1:
        raise fail(f"The land cover must have one band, not {raster.RasterCount}.")
    if raster.GetSpatialRef() is None:
        raise fail("The land cover has no coordinate system.")
    kind = raster.GetRasterBand(1).DataType
    if kind not in WHOLE_NUMBERS:
        raise fail(
            "The land cover must have whole numbers of up to 32 bits as classes, but it is"
            f" {gdal.GetDataTypeName(kind)}. Is it another kind of raster?"
        )
    return raster


def _measured(path: Path, what: str) -> gdal.Dataset:
    """A raster of measured values, not of classes."""
    raster = _open(path, "GTiff", gdal.OF_RASTER)
    if raster.RasterCount != 1:
        raise fail(f"The {what} must have one band, not {raster.RasterCount}.")
    if raster.GetSpatialRef() is None:
        raise fail(f"The {what} has no coordinate system.")
    band = raster.GetRasterBand(1)
    if gdal.DataTypeIsComplex(band.DataType):
        raise fail(f"The {what} must have plain numbers, but it has complex ones.")
    if band.GetScale() not in (None, 1) or band.GetOffset() not in (None, 0):
        raise fail(f"The {what} is stored with a scale or an offset. Save it as plain values.")
    return raster


def _elevation(path: Path) -> gdal.Dataset:
    raster = _measured(path, "elevation")
    band = raster.GetRasterBand(1)
    if band.GetUnitType().strip().lower() not in ("", "m", "metre", "metres", "meter", "meters"):
        raise fail(f"The heights are in {band.GetUnitType()[:20]}. Convert them to metres.")
    return raster


def _pixel(
    raster: gdal.Dataset,
    what: str,
    system: osr.SpatialReference,
    extent: tuple[float, float, float, float],
) -> float:
    """The size of a raster's cells on the plane, in metres, in the middle of the regions."""
    west, east, south, north = extent
    own = raster.GetSpatialRef().Clone()
    own.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    _, a, b, _, d, e = raster.GetGeoTransform()
    try:
        x, y, _ = osr.CoordinateTransformation(_system("EPSG:4326"), own).TransformPoint(
            (west + east) / 2, (south + north) / 2
        )
        to_plane = osr.CoordinateTransformation(own, system)
        x0, y0, _ = to_plane.TransformPoint(x, y)
        x1, y1, _ = to_plane.TransformPoint(x + a, y + d)
        x2, y2, _ = to_plane.TransformPoint(x + b, y + e)
    except RuntimeError:
        raise fail(ELSEWHERE.format(what)) from None
    size = math.sqrt(abs((x1 - x0) * (y2 - y0) - (x2 - x0) * (y1 - y0)))
    if not (math.isfinite(size) and size > 0):
        raise fail(ELSEWHERE.format(what))
    return size


ELSEWHERE = "The {} has no values where the regions are. Is it a map of another place?"


# --- The grid -----------------------------------------------------------------------------


@dataclass(frozen=True)
class Grid:
    """Cells whose edges are whole multiples of the cell size, as Europe's own grid has them."""

    left: float
    top: float
    columns: int
    rows: int
    cell: float

    @classmethod
    def around(cls, layer: ogr.Layer, cell: float) -> Grid:
        west, east, south, north = layer.GetExtent()
        left, top = math.floor(west / cell), math.ceil(north / cell)
        columns = max(math.ceil(east / cell) - left, 1)
        rows = max(top - math.floor(south / cell), 1)
        return cls(left * cell, top * cell, columns, rows, cell)

    def bounds(self, column: int, row: int, columns: int, rows: int) -> tuple[float, ...]:
        """West, south, east, north of a window of cells."""
        west, north = self.left + column * self.cell, self.top - row * self.cell
        return west, north - rows * self.cell, west + columns * self.cell, north

    def dataset(self, column: int, row: int, columns: int, rows: int) -> gdal.Dataset:
        """An empty raster in memory on a window of cells."""
        west, _, _, north = self.bounds(column, row, columns, rows)
        dataset = gdal.GetDriverByName("MEM").Create("", columns, rows, 1, gdal.GDT_Byte)
        dataset.SetGeoTransform((west, self.cell, 0, north, 0, -self.cell))
        return dataset


def _on_grid(
    raster: gdal.Dataset, pixel: float, grid: Grid, system: osr.SpatialReference, ring: int
) -> gdal.Dataset:
    """Measured values on the grid, with a ring of cells around it. Read as they are asked for.

    Smaller cells are averaged, and between larger ones the value is interpolated."""
    return gdal.Warp(
        "",
        raster,
        format="VRT",
        dstSRS=system,
        outputBounds=grid.bounds(-ring, -ring, grid.columns + 2 * ring, grid.rows + 2 * ring),
        xRes=grid.cell,
        yRes=grid.cell,
        resampleAlg="average" if pixel < 0.99 * grid.cell else "bilinear",
        overviewLevel="NONE",
        errorThreshold=0,
        outputType=gdal.GDT_Float32,
        workingType=gdal.GDT_Float32,
        dstNodata=math.nan,
        warpMemoryLimit=64,
        options=["-novshift"],
    )


@dataclass(frozen=True)
class Block:
    column: int
    row: int
    columns: int
    rows: int


def _blocks(grid: Grid, regions: ogr.Layer) -> list[Block]:
    """The blocks a region touches."""
    blocks = []
    for row in range(0, grid.rows, BLOCK):
        for column in range(0, grid.columns, BLOCK):
            block = Block(
                column, row, min(BLOCK, grid.columns - column), min(BLOCK, grid.rows - row)
            )
            regions.SetSpatialFilterRect(
                *grid.bounds(block.column, block.row, block.columns, block.rows)
            )
            if regions.GetNextFeature() is not None:
                blocks.append(block)
    regions.SetSpatialFilter(None)
    return blocks


def within(marked: np.ndarray, reach: float) -> np.ndarray:
    """The cells whose centre is at most ``reach`` cells from the centre of a marked one.

    Exact, unlike ``gdal.ComputeProximity``, which carries the nearest cell from neighbour to
    neighbour and now and then loses the real one.
    """
    whole = math.floor(reach + 1e-9)
    if whole == 0 or not marked.any():
        return marked.copy()
    rows, columns = marked.shape
    # How far the nearest marked cell of the same column is, counted from above and below.
    # Two bytes are enough: a block with its margin has at most BLOCK + 2 * MAX_REACH rows.
    far = np.int16(rows + whole + 1)
    index = np.arange(rows, dtype=np.int16)[:, None]
    above = np.maximum.accumulate(np.where(marked, index, -far), axis=0)
    below = np.minimum.accumulate(np.where(marked, index, np.int16(2 * far))[::-1], axis=0)[::-1]
    vertical = np.minimum(index - above, below - index)
    del above, below
    near = np.zeros_like(marked)
    for step in range(whole + 1):
        if step >= columns:
            break
        high = vertical <= math.floor(math.sqrt(max(reach * reach - step * step, 0)) + 1e-9)
        if step == 0:
            near |= high
        else:
            near[:, step:] |= high[:, :-step]
            near[:, :-step] |= high[:, step:]
    return near


def slope_pct(heights: np.ndarray, cell: float) -> np.ndarray:
    """The slope of each cell but the outer ones, in percent, from its eight neighbours (Horn).

    NaN where one of the nine heights is unknown."""
    west, east = heights[:, :-2], heights[:, 2:]
    across = east - west
    across = across[:-2] + 2 * across[1:-1] + across[2:]
    down = heights[2:] - heights[:-2]
    down = down[:, :-2] + 2 * down[:, 1:-1] + down[:, 2:]
    slope = np.hypot(across, down) * (100 / (8 * cell))
    slope[np.isnan(heights[1:-1, 1:-1])] = np.nan
    return slope


def _drawn(layers: list[ogr.Layer], dataset: gdal.Dataset) -> np.ndarray:
    """The cells of the raster whose centre is inside the polygons of any layer."""
    for layer in layers:
        gdal.RasterizeLayer(dataset, [1], layer, burn_values=[1])
    return dataset.GetRasterBand(1).ReadAsArray().astype(bool)


@dataclass
class Count:
    """Cells of one region."""

    cells: int = 0
    available: int = 0
    unknown: int = 0
    unknown_slope: int = 0
    measured: int = 0
    """Available cells with a value of wind or sun."""
    resource: float = 0.0
    """The sum of those values."""


# --- The run ------------------------------------------------------------------------------


@dataclass(frozen=True)
class Choices:
    technology: str
    mw_per_km2: float
    classes: list[int]
    settlement_classes: list[int]
    unknown_classes: list[int]
    distance: float
    cell: float
    max_slope: float | None
    distances: dict[str, float]
    """Of the layers to keep out."""

    @classmethod
    def of(cls, params: dict[str, Any]) -> Choices:
        defaults = DEFAULTS[params["technology"]]
        choices = cls(
            technology=params["technology"],
            mw_per_km2=float(params.get("mw_per_km2", defaults["mw_per_km2"])),
            classes=sorted(params.get("classes", defaults["classes"])),
            settlement_classes=sorted(params["settlement_classes"]),
            unknown_classes=sorted(params["unknown_classes"]),
            distance=float(params.get("settlement_distance_m", defaults["settlement_distance_m"])),
            cell=float(params["cell_m"]),
            max_slope=float(params["max_slope_pct"]) if "max_slope_pct" in params else None,
            distances={name: float(params[f"{name}_distance_m"]) for name in KEPT_OUT},
        )
        both = set(choices.classes) & set(choices.unknown_classes)
        if both:
            raise fail(f"Class {min(both)} can't be both allowed and unknown.")
        if choices.distance / choices.cell > MAX_REACH:
            raise fail(
                f"A distance of {choices.distance:g} m is more than {MAX_REACH} cells of"
                f" {choices.cell:g} m. Use larger cells."
            )
        return choices

    def check_inputs(self, inputs: dict[str, Path]) -> None:
        """A setting without its layer would change nothing, and nobody would see it."""
        if "elevation" in inputs and self.max_slope is None:
            raise fail(
                "There is an elevation raster, but no maximum slope. Set max_slope_pct, or leave"
                " the raster out."
            )
        if self.max_slope is not None and "elevation" not in inputs:
            raise fail(
                "There is a maximum slope, but no elevation raster to measure it on. Give one, or"
                " leave max_slope_pct empty."
            )
        for name, distance in self.distances.items():
            if distance > 0 and name not in inputs:
                raise fail(
                    f"There is a distance to {KEPT_OUT[name]}, but no such layer. Give the layer,"
                    f" or set {name}_distance_m to 0."
                )

    @property
    def measures(self) -> bool:
        """Whether anything depends on distances on the plane."""
        return self.distance > 0 or self.max_slope is not None or any(self.distances.values())


class Counter:
    """Goes through the blocks and counts the cells of each region."""

    def __init__(
        self,
        grid: Grid,
        system: osr.SpatialReference,
        landcover: gdal.Dataset,
        regions: ogr.Layer,
        kept_out: list[ogr.Layer],
        elevation: tuple[gdal.Dataset, float] | None,
        resource: tuple[gdal.Dataset, float] | None,
        choices: Choices,
    ) -> None:
        self.grid = grid
        self.regions = regions
        self.kept_out = kept_out
        self.choices = choices
        self.counts: dict[int, Count] = {}
        self.found: set[int] = set()
        self.settlement_seen = False
        self.slope_seen = False
        # Cells around a block from which a settlement can still reach into it.
        self.margin = math.floor(choices.distance / choices.cell + 1e-9)
        margin = self.margin
        # The grid with its margin, read from the source as it is asked for. Nearest cell, from
        # the full raster: overviews of classes may hold averages, which are other classes.
        self.land = gdal.Warp(
            "",
            landcover,
            format="VRT",
            dstSRS=system,
            outputBounds=grid.bounds(
                -margin, -margin, grid.columns + 2 * margin, grid.rows + 2 * margin
            ),
            xRes=choices.cell,
            yRes=choices.cell,
            resampleAlg="near",
            overviewLevel="NONE",
            errorThreshold=0,
            outputType=gdal.GDT_Int32,
            workingType=gdal.GDT_Int32,
            dstNodata=UNKNOWN,
            warpMemoryLimit=64,
        )
        # With the one cell around the grid that a slope needs.
        self.heights = elevation and _on_grid(*elevation, grid, system, ring=1)
        self.resource = resource and _on_grid(*resource, grid, system, ring=0)
        self._memory = ogr.GetDriverByName("MEM").CreateDataSource("")
        self._system = system

    def count(self, block: Block) -> None:
        margin = self.margin
        # The margin of the raster makes the place in it the place in the grid.
        land = self.land.GetRasterBand(1).ReadAsArray(
            block.column, block.row, block.columns + 2 * margin, block.rows + 2 * margin
        )
        inner = (
            slice(margin, margin + block.rows),
            slice(margin, margin + block.columns),
        )
        inside = land[inner]
        available = np.isin(inside, self.choices.classes)
        if self.choices.distance > 0:
            settlement = np.isin(land, self.choices.settlement_classes)
            if settlement.any():
                self.settlement_seen = True
                reach = self.choices.distance / self.choices.cell
                available &= ~within(settlement, reach)[inner]
        unknown = np.isin(inside, [UNKNOWN, *self.choices.unknown_classes])
        if self.kept_out:
            window = (block.column, block.row, block.columns, block.rows)
            for layer in self.kept_out:
                layer.SetSpatialFilterRect(*self.grid.bounds(*window))
            available &= ~_drawn(self.kept_out, self.grid.dataset(*window))
        unknown_slope = None
        if self.heights is not None:
            gentle, unknown_slope = self._slopes(block)
            available &= gentle
        resource = None
        if self.resource is not None:
            resource = self.resource.GetRasterBand(1).ReadAsArray(
                block.column, block.row, block.columns, block.rows
            )
        any_region = np.zeros_like(available)
        for feature_id, rows, columns, mask in self._regions_in(block):
            count = self.counts[feature_id]
            count.cells += int(np.count_nonzero(mask))
            count.available += int(np.count_nonzero(available[rows, columns] & mask))
            count.unknown += int(np.count_nonzero(unknown[rows, columns] & mask))
            if unknown_slope is not None:
                without = int(np.count_nonzero(unknown_slope[rows, columns] & mask))
                count.unknown_slope += without
                self.slope_seen |= without < np.count_nonzero(mask)
            if resource is not None:
                values = resource[rows, columns][available[rows, columns] & mask]
                values = values[np.isfinite(values)]
                count.measured += values.size
                count.resource += float(values.sum(dtype=np.float64))
            any_region[rows, columns] |= mask
        self.found.update(np.unique(inside[any_region & ~unknown]).tolist())

    def _slopes(self, block: Block) -> tuple[np.ndarray, np.ndarray]:
        """Where the slope is at most the limit, and where it is unknown."""
        gentle = np.empty((block.rows, block.columns), dtype=bool)
        unknown = np.empty_like(gentle)
        for top in range(0, block.rows, STRIP):
            rows = min(STRIP, block.rows - top)
            # The ring around the raster makes the cell above and left of the block its first.
            heights = self.heights.GetRasterBand(1).ReadAsArray(
                block.column, block.row + top, block.columns + 2, rows + 2
            )
            heights[~np.isfinite(heights)] = np.nan
            slope = slope_pct(heights, self.choices.cell)
            # Heights have about seven digits: a slope of just the limit stays within it.
            gentle[top : top + rows] = slope <= self.choices.max_slope + 1e-3
            unknown[top : top + rows] = np.isnan(slope)
        return gentle, unknown

    def _regions_in(self, block: Block) -> Iterator[tuple[int, slice, slice, np.ndarray]]:
        """Each region with cells in the block: one by one, because regions may overlap."""
        grid, cell = self.grid, self.grid.cell
        self.regions.SetSpatialFilterRect(
            *grid.bounds(block.column, block.row, block.columns, block.rows)
        )
        for feature in self.regions:
            west, east, south, north = feature.GetGeometryRef().GetEnvelope()
            left = max(math.floor((west - grid.left) / cell), block.column)
            right = min(math.ceil((east - grid.left) / cell), block.column + block.columns)
            top = max(math.floor((grid.top - north) / cell), block.row)
            bottom = min(math.ceil((grid.top - south) / cell), block.row + block.rows)
            if left >= right or top >= bottom:
                continue
            one = self._memory.CreateLayer("one", self._system, ogr.wkbMultiPolygon)
            alone = ogr.Feature(one.GetLayerDefn())
            alone.SetGeometry(feature.GetGeometryRef())
            one.CreateFeature(alone)
            mask = _drawn([one], grid.dataset(left, top, right - left, bottom - top))
            self._memory.DeleteLayer(0)
            yield (
                feature.GetFID(),
                slice(top - block.row, bottom - block.row),
                slice(left - block.column, right - block.column),
                mask,
            )


def run(job: karta_tool.Job) -> None:
    gdal.UseExceptions()
    ogr.UseExceptions()
    osr.UseExceptions()
    gdal.SetConfigOption("GDAL_CACHEMAX", "128")
    # The files are the only thing to read: nothing beside them, and no network.
    gdal.SetConfigOption("GDAL_DISABLE_READDIR_ON_OPEN", "EMPTY_DIR")
    gdal.SetConfigOption("GDAL_HTTP_MAX_RETRY", "0")
    gdal.SetConfigOption("OSR_DEFAULT_AXIS_MAPPING_STRATEGY", "TRADITIONAL_GIS_ORDER")

    choices = Choices.of(job.params)
    choices.check_inputs(job.inputs)
    job.progress(0, "Reading the regions")
    extent = _lonlat_extent(job.inputs["regions"])
    system = equal_area_system(job.params["crs"], extent)
    off = stretch(system, extent) if choices.measures else 0.0
    if off > MAX_STRETCH:
        raise fail(
            f"Distances are up to {off:.0%} wrong in {job.params['crs']} here, so distances and"
            " slopes would be too. Write auto as the coordinate system"
            + (
                ", and split the regions into smaller parts."
                if job.params["crs"] == "auto"
                else "."
            )
        )
    landcover = _landcover(job.inputs["landcover"])
    elevation = resource = None
    if "elevation" in job.inputs:
        heights = _elevation(job.inputs["elevation"])
        elevation = heights, _pixel(heights, "elevation", system, extent)
    if "resource" in job.inputs:
        measured = _measured(job.inputs["resource"], "raster of wind or sun")
        resource = measured, _pixel(measured, "raster of wind or sun", system, extent)

    plane = gdal.GetDriverByName("GPKG").Create(
        str(job.folder / "plane.gpkg"), 0, 0, 0, gdal.GDT_Unknown
    )
    regions = _to_plane(job.inputs["regions"], "regions", plane, "regions", system)
    if regions.GetFeatureCount() == 0:
        raise fail("The regions have no shapes.")
    kept_out = []
    around = regions.GetExtent()
    for name, what in KEPT_OUT.items():
        if name in job.inputs:
            job.progress(0.05, f"Reading the {what}")
            distance = choices.distances[name]
            lines = name in WITH_LINES
            source = job.inputs[name]
            kept_out.append(_to_plane(source, what, plane, name, system, distance, lines, around))

    grid = Grid.around(regions, choices.cell)
    if math.ceil(grid.rows / BLOCK) * math.ceil(grid.columns / BLOCK) > 1_000_000:
        raise fail(f"The regions are too far apart for cells of {choices.cell:g} m.")
    blocks = _blocks(grid, regions)
    cells = sum(block.columns * block.rows for block in blocks)
    if cells > MAX_CELLS:
        larger = choices.cell * math.sqrt(cells / MAX_CELLS)
        raise fail(
            f"The regions need {cells / 1e6:,.0f} million cells of {choices.cell:g} m; the most is"
            f" {MAX_CELLS / 1e6:,.0f} million. Use cells of about {math.ceil(larger / 10) * 10} m,"
            " or fewer regions."
        )

    counter = Counter(grid, system, landcover, regions, kept_out, elevation, resource, choices)
    counter.counts = {feature.GetFID(): Count() for feature in regions}
    for number, block in enumerate(blocks):
        job.progress(0.1 + 0.8 * number / len(blocks), "Counting cells")
        counter.count(block)
    counts = counter.counts.values()
    if any(count.cells for count in counts):
        _check_classes(counter, choices)
        if elevation is not None and not counter.slope_seen:
            raise fail(ELSEWHERE.format("elevation"))

    job.progress(0.9, "Writing the result")
    small, unknown, unmeasured, replaced = _write(job, regions, counter, choices)

    job.used |= {
        "technology": choices.technology,
        "mw_per_km2": choices.mw_per_km2,
        "classes": choices.classes,
        "settlement_distance_m": choices.distance,
        "settlement_classes": choices.settlement_classes if choices.distance > 0 else [],
        "unknown_classes": choices.unknown_classes,
        "cell_m": choices.cell,
        "crs": job.params["crs"] if job.params["crs"].lower() != "auto" else system.ExportToProj4(),
        "max_slope_pct": choices.max_slope,
        "elevation_cell_m": round(elevation[1], 1) if elevation else None,
        "resource": resource is not None,
        "resource_cell_m": round(resource[1], 1) if resource else None,
        "resource_unit": resource[0].GetRasterBand(1).GetUnitType()[:40] if resource else None,
    }
    for name in KEPT_OUT:
        job.used[name] = name in job.inputs
        job.used[f"{name}_distance_m"] = choices.distances[name]
    absent = [] if elevation is not None else ["steep land"]
    absent += [what for name, what in KEPT_OUT.items() if name not in job.inputs]
    if absent:
        job.note(
            f"Not given, so not taken out: {', '.join(absent)}. Where there is any, the result is"
            " too high."
        )
    kinds = [kind for kind, where in unknown.items() if where]
    if kinds:
        names = list(dict.fromkeys(name for kind in kinds for name in unknown[kind]))
        job.note(
            f"{_named(names)}: more than 1 % of the {' or the '.join(kinds)} is unknown and"
            " counts as unavailable, so the result is too low."
        )
    if small:
        job.note(f"{_named(small)}: smaller than a cell, so there is no result. Use smaller cells.")
    if choices.distance > 0 and not counter.settlement_seen:
        job.note(
            f"The land cover has no settlement here (class {_listed(choices.settlement_classes)}),"
            f" so the distance of {choices.distance:g} m changed nothing. Check the class numbers."
        )
    elif off > 0.02:
        job.note(f"Distances are up to {off:.0%} wrong in this coordinate system.")
    if unmeasured:
        job.note(
            f"{_named(unmeasured)}: more than 1 % of the available land has no value of wind or"
            " sun. The average leaves it out."
        )
    if elevation and elevation[1] > 1.5 * choices.cell:
        job.note(
            f"The elevation has cells of about {elevation[1]:.0f} m, larger than the grid's"
            f" {choices.cell:g} m. It misses short steep slopes, so the result can be too high."
        )
    if replaced:
        job.note(f"The regions had these fields already; they were replaced: {_listed(replaced)}.")
    if len(job.notes) > karta_tool.NOTES:
        last = karta_tool.NOTES - 1
        together = " ".join(job.notes[last:])
        del job.notes[last:]
        job.note(together)


def _check_classes(counter: Counter, choices: Choices) -> None:
    if not counter.found:
        raise fail(
            "The land cover has no values where the regions are. Is it a map of another place?"
        )
    if not counter.found & set(choices.classes):
        raise fail(
            f"None of the allowed classes ({_listed(choices.classes)}) is in the regions. The land"
            f" cover has {_listed(sorted(counter.found))} there. Fill in the classes of this map."
        )


def _listed(values: list) -> str:
    more = f" and {len(values) - 25} more" if len(values) > 25 else ""
    return ", ".join(map(str, values[:25])) + more


def _named(names: list[str]) -> str:
    more = f" and {len(names) - 5} more" if len(names) > 5 else ""
    return ", ".join(name[:40] for name in names[:5]) + more


def _write(
    job: karta_tool.Job, plane: ogr.Layer, counter: Counter, choices: Choices
) -> tuple[list[str], dict[str, list[str]], list[str], list[str]]:
    """The regions with the numbers. Gives those without a cell, those where much is unknown (by
    what that is), those where much of the available land has no value of wind or sun, and the
    fields that were replaced."""
    source = _open(job.inputs["regions"], "GPKG", gdal.OF_VECTOR)
    layer = source.GetLayer(0)
    definition = layer.GetLayerDefn()
    name_field = definition.GetFieldIndex(job.params["region_field"])
    if name_field < 0:
        raise fail(f"The regions have no field {job.params['region_field']}.")
    target = gdal.GetDriverByName("GPKG").Create(str(job.result), 0, 0, 0, gdal.GDT_Unknown)
    wgs84 = _system("EPSG:4326")
    from_system = layer.GetSpatialRef().Clone()
    from_system.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    transform = (
        None if from_system.IsSame(wgs84) else osr.CoordinateTransformation(from_system, wgs84)
    )
    # The names of the columns that aren't fields. By default they are fid and geom, which a
    # region may have as fields.
    options = ["FID=karta_fid", "GEOMETRY_NAME=karta_geom"]
    result = target.CreateLayer("available_land", wgs84, ogr.wkbMultiPolygon, options)
    added = {field["name"]: field["type"] for field in MANIFEST["output"]["fields"]}
    replaced = []
    places = []  # Of the source's fields in the result; -1 is not there.
    for index in range(definition.GetFieldCount()):
        field = definition.GetFieldDefn(index)
        if field.GetName().lower() in added:
            replaced.append(field.GetName())
            places.append(-1)
        else:
            places.append(result.GetLayerDefn().GetFieldCount())
            result.CreateField(field)
    for name, kind in added.items():
        result.CreateField(ogr.FieldDefn(name, OUTPUT_TYPES[kind]))

    small: list[str] = []
    unmeasured: list[str] = []
    unknown: dict[str, list[str]] = {"land cover": [], "slope": []}
    square_km = choices.cell**2 / 1e6
    result.StartTransaction()
    for feature in layer:
        copy = ogr.Feature(result.GetLayerDefn())
        copy.SetFromWithMap(feature, True, places)
        copy.SetFID(feature.GetFID())
        geometry = feature.GetGeometryRef()
        if geometry is not None:
            geometry = ogr.ForceToMultiPolygon(geometry.GetLinearGeometry())
            if transform:
                geometry.Transform(transform)
            copy.SetGeometryDirectly(geometry)
        copy["technology"] = choices.technology
        copy["mw_per_km2"] = choices.mw_per_km2
        count = counter.counts.get(feature.GetFID())
        if count is not None:
            on_plane = plane.GetFeature(feature.GetFID())  # Kept: its shape lives in it.
            copy["area_km2"] = on_plane.GetGeometryRef().GetArea() / 1e6
            name = feature.GetFieldAsString(name_field) or f"region {feature.GetFID()}"
            if count.cells == 0:
                small.append(name)
            else:
                available = count.available * square_km
                copy["available_km2"] = available
                copy["available_pct"] = 100 * count.available / count.cells
                copy["unknown_pct"] = 100 * count.unknown / count.cells
                copy["p_nom_max_mw"] = available * choices.mw_per_km2
                if count.unknown > 0.01 * count.cells:
                    unknown["land cover"].append(name)
                if counter.resource is not None and count.available:
                    without = count.available - count.measured
                    copy["unknown_resource_pct"] = 100 * without / count.available
                    if count.measured:
                        copy["resource_mean"] = count.resource / count.measured
                    if without > 0.01 * count.available:
                        unmeasured.append(name)
                if counter.heights is not None:
                    copy["unknown_slope_pct"] = 100 * count.unknown_slope / count.cells
                    if count.unknown_slope > 0.01 * count.cells:
                        unknown["slope"].append(name)
        result.CreateFeature(copy)
    result.CommitTransaction()
    target.Close()
    return small, unknown, unmeasured, replaced


if __name__ == "__main__":
    karta_tool.serve(MANIFEST, run)
