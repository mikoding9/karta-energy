# SPDX-License-Identifier: MIT
"""Runs both tools in a row inside a real Karta: the areas of two nodes, then the land in them.

python3 run.py PLACE ENV

PLACE is the folder that place.py added its nodes to. ENV is the .env of a throwaway Karta.
Nothing of it is printed. It needs only Python.
"""

import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

FIRST = Path(__file__).resolve().parents[2] / "available-land" / "in-karta" / "run.py"
SPEC = importlib.util.spec_from_file_location("first_tool_in_karta", FIRST)
assert SPEC and SPEC.loader  # noqa: S101
first = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(first)

# The first 40 columns of the first square are cropland, 30 of the second, and all of the third.
WANTED = {
    "west": {"node_area_km2": 100, "nodes_here": 1, "available_km2": 40},
    "east": {"node_area_km2": 200, "nodes_here": 1, "available_km2": 130},
}


def make(karta: Any, title: str, source: str, name: str, inputs: dict, params: dict) -> tuple:
    """A new layer from one tool: its id, and its rows by name."""
    step = {"tool": "custom", "name": name, "inputs": inputs, "params": params}
    recipe = {"version": 1, "source": source, "steps": [step]}
    asked = {"title": title, "follow": False, "recipe": recipe}
    layer = karta.job(karta("POST", "/api/recipes", asked)["job"])["layerIds"][0]
    items = karta("GET", f"/api/layers/{layer}/items?limit=10")["items"]
    print(json.dumps([item["properties"] for item in items], indent=1))
    return layer, {item["properties"]["name"]: item["properties"] for item in items}


def main(place: Path, env: Path) -> None:
    lines = (line.partition("=") for line in env.read_text().splitlines())
    karta = first.Karta({name: value for name, _, value in lines})
    tool = karta.wait_for_tool("node-areas")
    print(f"Karta sees {tool['name']} {tool['version']}.")
    nodes = karta.upload(place / "nodes.gpkg", "vector")
    boundaries = karta.upload(place / "boundaries.gpkg", "vector")
    landcover = karta.upload(place / "landcover.tif", "raster")
    settings = {"kind": "data", "band": 1, "nodata": 255, "categorical": True}
    asked = {"settings": settings}
    karta.job(karta("POST", f"/api/layers/{landcover}/reprocess", asked)["job"])

    params: dict[str, Any] = {"node_field": "name", "cross_boundaries": True}
    inputs = {"boundaries": boundaries}
    areas, found = make(karta, "Areas of the nodes", nodes, "node-areas", inputs, params)
    params = {"technology": "onshore_wind", "region_field": "name"}
    inputs = {"landcover": landcover}
    _, land = make(karta, "Land of the nodes", areas, "available-land", inputs, params)

    wrong = []
    for name, wanted in WANTED.items():
        for field, value in wanted.items():
            rows = land if field == "available_km2" else found
            real = rows.get(name, {}).get(field)
            if real is None or abs(real - value) > 1e-3:
                wrong.append(f"{name}: {field} is {real}, not {value}")
    if len(found) != len(WANTED) or len(land) != len(WANTED):
        wrong.append(f"There are {len(found)} and {len(land)} areas, not {len(WANTED)}.")
    if wrong:
        sys.exit("\n".join(wrong))
    print("Every number is the one counted by hand.")


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
