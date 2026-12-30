# SPDX-License-Identifier: MIT
"""The example, solved by hand. LIMITS names the table that to_pypsa.py made from the tool."""

import os

import model
import pandas as pd
import pytest


def table(**limits: float) -> pd.DataFrame:
    rows = [(bus, "onwind", limit) for bus, limit in limits.items()]
    return pd.DataFrame(rows, columns=["bus", "carrier", "p_nom_max"])


def test_the_tool_gives_the_limits() -> None:
    # 40, 30 and 100 km2, with 3 MW on each.
    found = pd.read_csv(os.environ["LIMITS"])
    assert found.to_dict("list") == {
        "bus": ["A", "B", "C"],
        "carrier": ["onwind"] * 3,
        "p_nom_max": pytest.approx([120, 90, 300]),
    }


def test_without_limits_everything_is_built_in_the_windiest_region() -> None:
    # 100 MW from turbines that give half of their capacity.
    built, cost = model.solve(model.build())
    assert built == pytest.approx({"A": 200, "B": 0, "C": 0}, abs=1e-4)
    assert cost == pytest.approx(20_000)


def test_limits_move_it_to_the_next_best() -> None:
    # A is full at 120 and gives 60 MW. B is full at 90 and gives 36. The last 4 MW need 16 in C.
    network = model.build()
    model.set_limits(network, pd.read_csv(os.environ["LIMITS"]))
    built, cost = model.solve(network)
    assert built == pytest.approx({"A": 120, "B": 90, "C": 16}, abs=1e-4)
    assert cost == pytest.approx(22_600)


def test_a_limit_of_zero_is_a_limit() -> None:
    network = model.build()
    model.set_limits(network, table(A=0, B=300, C=0))
    assert model.solve(network)[0] == pytest.approx({"A": 0, "B": 250, "C": 0}, abs=1e-4)


@pytest.mark.parametrize(
    ("limits", "message"),
    [
        (table(A=1, B=1, C=1, D=1), "can't build onwind at the bus D"),
        (table(A=1, B=1), "no limit for C onwind"),
        (table(A=1, B=1, C=float("nan")), "is empty, or less"),
        (pd.concat([table(A=1, B=1, C=1), table(A=2)]), "two limits for onwind at the bus A"),
    ],
)
def test_tables_that_do_not_fit(limits: pd.DataFrame, message: str) -> None:
    network = model.build()
    before = network.generators.copy()
    with pytest.raises(ValueError, match=message):
        model.set_limits(network, limits)
    pd.testing.assert_frame_equal(network.generators, before)


def test_models_it_cannot_limit() -> None:
    network = model.build()
    network.generators.loc["A onwind", "p_nom_min"] = 50
    with pytest.raises(ValueError, match="less than what stands there now"):
        model.set_limits(network, table(A=40, B=1, C=1))
    network.add("Generator", "A 1 onwind", bus="A", carrier="onwind", p_nom_extendable=True)
    with pytest.raises(ValueError, match="2 classes of onwind at the bus A"):
        model.set_limits(network, table(A=60, B=1, C=1))
