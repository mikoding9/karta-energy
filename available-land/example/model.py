# SPDX-License-Identifier: MIT
# /// script
# requires-python = ">=3.11"
# dependencies = ["pypsa==1.4.0"]
#
# [tool.uv]
# exclude-newer = "2026-12-30T00:00:00Z"
# ///
"""A small PyPSA model, solved with and without the limits of available-land.

uv run model.py limits.csv

Three regions, and 100 MW to supply in C for one hour. A is the windiest, then B, then C. Wind
costs the same everywhere, so without limits the model builds only in A.
"""

import sys

import pandas as pd
import pypsa

WIND = {"A": 0.5, "B": 0.4, "C": 0.25}
"""Output in this hour, as a share of the capacity."""
DEMAND = 100.0
COST = 100.0
"""Of a MW of wind, in every region."""


def set_limits(network: pypsa.Network, limits: pd.DataFrame) -> None:
    """Puts the table of to_pypsa.py into a model, or raises and changes nothing."""
    generators = network.generators
    places = {}
    for row in limits.itertuples():
        here = generators.index[
            (generators["bus"] == row.bus)
            & (generators["carrier"] == row.carrier)
            & generators["p_nom_extendable"].astype(bool)
        ]
        what = f"{row.carrier} at the bus {row.bus}"
        if len(here) == 0:
            raise ValueError(f"The model can't build {what}. Do the names match?")
        if len(here) > 1:
            raise ValueError(
                f"The model has {len(here)} classes of {what}. One limit can't be divided between"
                " them. Build the model with one class."
            )
        if here[0] in places:
            raise ValueError(f"The table has two limits for {what}.")
        if not row.p_nom_max >= generators.at[here[0], "p_nom_min"]:
            raise ValueError(f"The limit of {what} is empty, or less than what stands there now.")
        places[here[0]] = row.p_nom_max
    open_ends = generators.index[
        generators["carrier"].isin(limits["carrier"])
        & generators["p_nom_extendable"].astype(bool)
        & ~generators.index.isin(list(places))
    ]
    if len(open_ends):
        raise ValueError(f"The table has no limit for {', '.join(open_ends)}.")
    for name, limit in places.items():
        network.generators.loc[name, "p_nom_max"] = limit


def build() -> pypsa.Network:
    network = pypsa.Network()
    network.add("Carrier", ["onwind", "grid"])
    for bus, share in WIND.items():
        network.add("Bus", bus)
        network.add(
            "Generator",
            f"{bus} onwind",
            bus=bus,
            carrier="onwind",
            p_nom_extendable=True,
            p_max_pu=share,
            capital_cost=COST,
        )
    for bus in "AB":
        network.add("Link", f"{bus} to C", bus0=bus, bus1="C", carrier="grid", p_nom=1000)
    network.add("Load", "C", bus="C", p_set=DEMAND)
    return network


def solve(network: pypsa.Network) -> tuple[dict[str, float], float]:
    """The capacity built in each region, in MW, and what it costs."""
    status, condition = network.optimize(solver_name="highs")
    if (status, condition) != ("ok", "optimal"):
        raise RuntimeError(f"The solver stopped with {status}, {condition}.")
    built = network.generators["p_nom_opt"]
    return {bus: float(built[f"{bus} onwind"]) for bus in WIND}, float(network.objective)


def main(table: str) -> None:
    free, cost = solve(build())
    network = build()
    # Names stay text: a bus can be called 007.
    limits = pd.read_csv(table, dtype={"bus": str, "carrier": str}, keep_default_na=False)
    limits["p_nom_max"] = pd.to_numeric(limits["p_nom_max"])
    set_limits(network, limits)
    held, more = solve(network)
    print("| Region | Limit, MW | Built without limits, MW | Built with limits, MW |")
    print("|---|--:|--:|--:|")
    for bus in WIND:
        limit = network.generators.at[f"{bus} onwind", "p_nom_max"]
        print(f"| {bus} | {limit:.0f} | {free[bus]:.0f} | {held[bus]:.0f} |")
    print(f"| Cost | | {cost:,.0f} | {more:,.0f} |")


if __name__ == "__main__":
    main(sys.argv[1])
