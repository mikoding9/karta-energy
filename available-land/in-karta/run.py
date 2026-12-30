# SPDX-License-Identifier: MIT
"""Runs the tool as a step of a recipe inside a real Karta, and checks the new layer.

python3 run.py PLACE ENV

PLACE is the folder that ../example/place.py made. ENV is the .env of a throwaway Karta, which
has the address and the admin's password. Nothing of it is printed. It needs only Python.
"""

import http.cookiejar
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

PARAMS = {
    "technology": "onshore_wind",
    "region_field": "name",
    "roads_distance_m": 60,
    "max_slope_pct": 10,
}
# The road takes two columns of 100 cells from C.
WANTED = {"A": 40, "B": 30, "C": 98}


class Karta:
    def __init__(self, settings: dict[str, str]) -> None:
        self.url = settings["KARTA_PUBLIC_APP_URL"]
        cookies = urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar())
        self.opener = urllib.request.build_opener(cookies)
        body = {
            "email": settings["KARTA_ADMIN_EMAIL"],
            "password": settings["KARTA_ADMIN_PASSWORD"],
        }
        self("POST", "/api/auth/sign-in/email", body)

    def __call__(self, method: str, path: str, body: Any = None) -> Any:
        headers = {"Origin": self.url}
        data = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode()
        request = urllib.request.Request(  # noqa: S310
            self.url + path, data, headers, method=method
        )
        try:
            with self.opener.open(request, timeout=60) as answer:
                return json.loads(answer.read() or b"null")
        except urllib.error.HTTPError as error:
            text = error.read().decode(errors="replace")[:500]
            sys.exit(f"{method} {path}: {error.code} {text}")

    def job(self, job: dict) -> dict:
        """Waits until it has succeeded."""
        end = time.monotonic() + 180
        while time.monotonic() < end:
            job = self("GET", f"/api/jobs/{job['id']}")["job"]
            if job["status"] == "succeeded":
                return job
            if job["status"] in ("failed", "cancelled"):
                sys.exit(f"The job {job['type']} has {job['status']}: {job['error']}")
            time.sleep(0.5)
        sys.exit(f"The job {job['type']} didn't end in 3 minutes.")

    def upload(self, path: Path, kind: str) -> str:
        """Gives the id of the new layer."""
        content = path.read_bytes()
        media = "image/tiff" if kind == "raster" else "application/geopackage+sqlite3"
        about = {"filename": path.name, "size": len(content), "contentType": media}
        sent = self("POST", "/api/uploads", about)
        request = urllib.request.Request(  # noqa: S310
            sent["url"], content, sent["headers"], method="PUT"
        )
        with urllib.request.urlopen(request, timeout=60):  # noqa: S310
            pass
        done = self("POST", f"/api/uploads/{sent['upload']['id']}/complete", {"kind": kind})
        return self.job(done["job"])["layerIds"][0]

    def wait_for_tool(self, name: str) -> dict:
        """The worker asks its tools when it starts, and then every few minutes."""
        tools = []
        for _ in range(60):
            tools = self("GET", "/api/tools")["tools"]
            for tool in tools:
                if tool["name"] == name and tool["state"] == "ok":
                    return tool
            time.sleep(2)
        sys.exit(f"Karta doesn't see the tool: {json.dumps(tools)[:1000]}")


def main(place: Path, env: Path) -> None:
    lines = (line.partition("=") for line in env.read_text().splitlines())
    karta = Karta({name: value for name, _, value in lines})
    tool = karta.wait_for_tool("available-land")
    print(f"Karta sees {tool['name']} {tool['version']}.")
    source = karta.upload(place / "regions.gpkg", "vector")
    layers = {"roads": karta.upload(place / "roads.gpkg", "vector")}
    # Karta makes a picture of a raster unless told that it holds values.
    rasters = {
        "landcover": {"categorical": True},
        "elevation": {"elevation": True},
        "resource": {},
    }
    for name, more in rasters.items():
        layers[name] = karta.upload(place / f"{name}.tif", "raster")
        settings = {"kind": "data", "band": 1, "nodata": 255, **more}
        path = f"/api/layers/{layers[name]}/reprocess"
        karta.job(karta("POST", path, {"settings": settings})["job"])
    step = {"tool": "custom", "name": "available-land", "inputs": layers, "params": PARAMS}
    recipe = {"version": 1, "source": source, "steps": [step]}
    asked = {"title": "Available land", "follow": False, "recipe": recipe}
    result = karta.job(karta("POST", "/api/recipes", asked)["job"])["layerIds"][0]
    items = karta("GET", f"/api/layers/{result}/items?limit=10")["items"]
    found = {item["properties"]["name"]: item["properties"] for item in items}
    said = karta("GET", f"/api/layers/{result}/recipe")["usedTools"][0]
    print(json.dumps({"found": found, "used": said["used"], "notes": said["notes"]}, indent=1))
    wrong = []
    for name, land in WANTED.items():
        wanted = {
            "available_km2": land,
            "p_nom_max_mw": 3 * land,
            "unknown_pct": 0,
            "unknown_slope_pct": 0,
            "resource_mean": 7.5,
            "unknown_resource_pct": 0,
        }
        for field, value in wanted.items():
            real = found.get(name, {}).get(field)
            if real is None or abs(real - value) > 1e-6:
                wrong.append(f"{name}: {field} is {real}, not {value}")
    if len(found) != len(WANTED):
        wrong.append(f"There are {len(found)} regions, not {len(WANTED)}.")
    if wrong:
        sys.exit("\n".join(wrong))
    print("Every number is the one counted by hand.")


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
