# SPDX-License-Identifier: MIT
"""Writes the results of available-land as a table for a PyPSA model.

python3 to_pypsa.py result.gpkg --region-field name --carrier onwind --out limits.csv

The table has a row for each region: bus, carrier and p_nom_max, in MW. It needs Python 3.11 or
newer and nothing else, because a GeoPackage is a SQLite file.
"""

from __future__ import annotations

import argparse
import csv
import math
import sqlite3
import sys
from pathlib import Path

LIMIT = "p_nom_max_mw"


class Problem(Exception):
    """Stops the script with this message."""


def _quoted(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _listed(names: list[str]) -> str:
    return ", ".join(names[:10]) + (f" and {len(names) - 10} more" if len(names) > 10 else "")


def read_limits(path: Path, region_field: str) -> dict[str, float]:
    """The most that may be built in each region, in MW."""
    if not path.is_file():
        raise Problem(f"There is no file {path}.")
    try:
        database = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
        try:
            found = database.execute(
                "SELECT table_name FROM gpkg_contents WHERE data_type = 'features'"
            ).fetchall()
            if len(found) != 1:
                raise Problem(f"{path} must have one layer, not {len(found)}.")
            table = _quoted(found[0][0])
            columns = [row[1] for row in database.execute(f"PRAGMA table_info({table})")]
            for name in (region_field, LIMIT):
                if name not in columns:
                    raise Problem(f"{path} has no field {name}. It has {_listed(columns)}.")
            rows = database.execute(
                f"SELECT {_quoted(region_field)}, {_quoted(LIMIT)} FROM {table}"  # noqa: S608
            ).fetchall()
        finally:
            database.close()
    except sqlite3.Error as error:
        raise Problem(f"{path} can't be read as a GeoPackage: {error}.") from None
    if not rows:
        raise Problem(f"{path} has no regions.")
    limits: dict[str, float] = {}
    empty, twice = [], []
    for region, limit in rows:
        name = "" if region is None else str(region)
        if not name.strip():
            raise Problem(f"A region has no name in the field {region_field}.")
        if name in limits or name in empty:
            twice.append(name)
        elif not isinstance(limit, int | float) or not math.isfinite(limit) or limit < 0:
            empty.append(name)
        else:
            limits[name] = float(limit)
    if twice:
        raise Problem(
            f"Two regions have the same name: {_listed(twice)}. A bus can have only one limit."
        )
    if empty:
        raise Problem(
            f"These regions have no result: {_listed(empty)}. In PyPSA that could mean no limit at"
            " all. Run the tool with smaller cells, or take these regions out."
        )
    return limits


def write_table(path: Path, carrier: str, limits: dict[str, float], overwrite: bool) -> None:
    try:
        with path.open("w" if overwrite else "x", encoding="utf-8", newline="") as file:
            table = csv.writer(file, lineterminator="\n")
            table.writerow(["bus", "carrier", "p_nom_max"])
            table.writerows([bus, carrier, limit] for bus, limit in limits.items())
    except FileExistsError:
        raise Problem(f"{path} exists; --overwrite replaces it.") from None
    except OSError as error:
        raise Problem(f"{path} can't be written: {error.strerror}.") from None


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").partition("\n")[0])
    parser.add_argument("result", type=Path, help="the GeoPackage that available-land wrote")
    parser.add_argument("--region-field", required=True, help="the field with the bus's name")
    parser.add_argument("--carrier", required=True, help="as in the model: onwind, solar, ...")
    parser.add_argument("--out", required=True, type=Path, help="the CSV file to write")
    parser.add_argument("--overwrite", action="store_true", help="replace the file of --out")
    given = parser.parse_args(arguments)
    try:
        if not given.carrier.strip():
            raise Problem("The carrier is empty.")
        limits = read_limits(given.result, given.region_field)
        write_table(given.out, given.carrier, limits, given.overwrite)
    except Problem as problem:
        print(problem, file=sys.stderr)
        return 1
    print(f"{len(limits)} regions, {sum(limits.values()):,.0f} MW of {given.carrier} at most.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
