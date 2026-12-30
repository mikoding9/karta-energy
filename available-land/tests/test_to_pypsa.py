# SPDX-License-Identifier: MIT
"""The table for PyPSA. These tests need no GDAL."""

import importlib.util
import sqlite3
from pathlib import Path
from typing import Any

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "to_pypsa.py"
SPEC = importlib.util.spec_from_file_location("to_pypsa", SCRIPT)
assert SPEC and SPEC.loader
to_pypsa = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(to_pypsa)


def result(folder: Path, *rows: tuple[Any, Any], layers: int = 1) -> Path:
    """What the script reads of a GeoPackage: the list of layers, and one table."""
    path = folder / "result.gpkg"
    path.unlink(missing_ok=True)
    database = sqlite3.connect(path)
    database.execute("CREATE TABLE gpkg_contents (table_name TEXT, data_type TEXT)")
    for number in range(layers):
        database.execute("INSERT INTO gpkg_contents VALUES (?, 'features')", (f"land {number}",))
    database.execute('CREATE TABLE "land 0" ("the ""name""", p_nom_max_mw REAL)')
    database.executemany('INSERT INTO "land 0" VALUES (?, ?)', rows)
    database.commit()
    database.close()
    return path


def run(path: Path, *more: str, field: str = 'the "name"') -> int:
    out = str(path.parent / "limits.csv")
    options = ["--region-field", field, "--carrier", "onwind", "--out", out]
    return to_pypsa.main([str(path), *options, *more])


def test_the_table(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # A number as a name, a comma in one, and a region where nothing may be built.
    assert run(result(tmp_path, ("DE0 0", 120.5), (7, 30), ("a, b", 0))) == 0
    wanted = 'bus,carrier,p_nom_max\nDE0 0,onwind,120.5\n7,onwind,30.0\n"a, b",onwind,0.0\n'
    assert (tmp_path / "limits.csv").read_text() == wanted
    assert capsys.readouterr().out == "3 regions, 150 MW of onwind at most.\n"


@pytest.mark.parametrize(
    ("rows", "message"),
    [
        ([("A", 1), ("B", None), ("C", 2)], "These regions have no result: B."),
        ([("A", 1), ("A", 2)], "Two regions have the same name: A."),
        ([("A", None), ("A", 2)], "Two regions have the same name: A."),
        ([("A", 1), (None, 2)], "A region has no name"),
        ([("A", 1), (" ", 2)], "A region has no name"),
        ([("A", -1)], "no result: A."),
        ([("A", float("inf"))], "no result: A."),
        ([("A", "many")], "no result: A."),
        ([], "has no regions."),
    ],
)
def test_what_it_refuses(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], rows: list, message: str
) -> None:
    assert run(result(tmp_path, *rows)) == 1
    assert message in capsys.readouterr().err
    assert not (tmp_path / "limits.csv").exists()


def test_files_it_cannot_use(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert run(tmp_path / "none.gpkg") == 1
    assert "There is no file" in capsys.readouterr().err
    assert run(result(tmp_path, ("A", 1), layers=2)) == 1
    assert "must have one layer, not 2." in capsys.readouterr().err
    assert run(result(tmp_path, ("A", 1)), field="iso") == 1
    assert "has no field iso." in capsys.readouterr().err
    (tmp_path / "text.gpkg").write_text("not a database, but long enough to look like a file")
    assert run(tmp_path / "text.gpkg") == 1
    assert "can't be read as a GeoPackage" in capsys.readouterr().err


def test_a_table_is_not_replaced_by_accident(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = result(tmp_path, ("A", 1))
    (tmp_path / "limits.csv").write_text("mine")
    assert run(path) == 1
    assert "--overwrite replaces it" in capsys.readouterr().err
    assert (tmp_path / "limits.csv").read_text() == "mine"
    assert run(path, "--overwrite") == 0
    assert (tmp_path / "limits.csv").read_text().endswith("A,onwind,1.0\n")
