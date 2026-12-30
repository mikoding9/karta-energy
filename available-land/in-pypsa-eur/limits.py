# SPDX-License-Identifier: MIT
"""Puts the tool's limits into a network of PyPSA-Eur, and shows what they change.

python3 limits.py put FOLDER NETWORK
python3 limits.py result FOLDER SOLVED

FOLDER is the one that place.py made, with a table of to_pypsa.py for each carrier in it. Runs
with PyPSA-Eur's own Python.
"""

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pypsa

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "example"))
from model import set_limits

CARRIERS = ("onwind", "solar", "solar-hsat")
SLACK = 1.0
"""MW that a solver may be off."""


def put(folder: Path, target: Path) -> None:
    ours = pd.concat([pd.read_csv(folder / f"{name}.csv") for name in CARRIERS], ignore_index=True)
    network = pypsa.Network(folder / "composed.nc")
    keys = ["bus", "carrier"]
    generators = network.generators[network.generators["p_nom_extendable"].astype(bool)]
    built = generators.groupby(keys)["p_nom_min"].sum().rename("stands")
    table = ours.merge(pd.read_csv(folder / "theirs.csv"), "outer", keys, suffixes=("", "_theirs"))
    table = table.merge(built.reset_index(), "left", keys)
    print("| Region | Carrier | Tool, MW | PyPSA-Eur, MW | PyPSA-Eur is | Stands now, MW |")
    print("|---|---|--:|--:|--:|--:|")
    for row in table.sort_values(["carrier", "bus"]).itertuples():
        more = f"{100 * (row.p_nom_max_theirs / row.p_nom_max - 1):+.2f} %"
        numbers = f"{row.p_nom_max:,.1f} | {row.p_nom_max_theirs:,.1f} | {more} | {row.stands:,.1f}"
        print(f"| {row.bus} | {row.carrier} | {numbers} |")
    for carrier, rows in table.groupby("carrier"):
        both = rows["p_nom_max"].sum(), rows["p_nom_max_theirs"].sum()
        more = f"{100 * (both[1] / both[0] - 1):+.2f} %"
        print(f"| **All** | {carrier} | {both[0]:,.1f} | {both[1]:,.1f} | {more} | |")
    print(flush=True)
    set_limits(network, ours)
    target.parent.mkdir(parents=True, exist_ok=True)
    network.export_to_netcdf(target)


def cost(network: pypsa.Network) -> float:
    """As PyPSA-Eur's own check adds it up."""
    return np.nansum(network.statistics.capex()) + np.nansum(network.statistics.opex())


def result(folder: Path, solved: Path) -> None:
    before, after = pypsa.Network(folder / "solved.nc"), pypsa.Network(solved)
    print("| | With PyPSA-Eur's limits | With the tool's limits |\n|---|--:|--:|")
    print(f"| Cost of the system | {cost(before):,.0f} | {cost(after):,.0f} |")
    built = [n.generators.groupby("carrier")["p_nom_opt"].sum() for n in (before, after)]
    for carrier in sorted(set(built[0].index) | set(built[1].index)):
        sizes = [f"{one.get(carrier, 0):,.0f}" for one in built]
        print(f"| {carrier}, MW | {sizes[0]} | {sizes[1]} |")
    wrong = []
    limits = {name: pd.read_csv(folder / f"{name}.csv").set_index("bus") for name in CARRIERS}
    generators = after.generators
    used = {}
    for carrier, table in limits.items():
        here = generators[generators["carrier"] == carrier]
        used[carrier] = here.groupby("bus")["p_nom_opt"].sum()
        for bus, most in table["p_nom_max"].items():
            if used[carrier].get(bus, 0) > most + SLACK:
                wrong.append(f"{carrier} in {bus}: {used[carrier][bus]:,.1f} of {most:,.1f} MW")
    # Both kinds of solar stand on the same land.
    for bus, most in limits["solar"]["p_nom_max"].items():
        share = most / limits["solar-hsat"].at[bus, "p_nom_max"]
        both = used["solar"].get(bus, 0) + share * used["solar-hsat"].get(bus, 0)
        if both > most + SLACK:
            wrong.append(f"both kinds of solar in {bus}: {both:,.1f} of {most:,.1f} MW")
    full = [
        f"{carrier} in {bus}"
        for carrier, table in limits.items()
        for bus, most in table["p_nom_max"].items()
        if used[carrier].get(bus, 0) > most - SLACK
    ]
    print(f"\nLimits that are reached: {', '.join(full) or 'none'}.")
    if wrong:
        sys.exit("More is built than the limit allows: " + "; ".join(wrong))
    print("No limit is exceeded, also not by both kinds of solar together.")


if __name__ == "__main__":
    {"put": put, "result": result}[sys.argv[1]](Path(sys.argv[2]), Path(sys.argv[3]))
