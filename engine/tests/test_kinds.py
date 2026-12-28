"""What kind of CAD file some bytes are. protocol/fixtures/cad/kinds.json pins it for the engine and the app."""
import json
from pathlib import Path

import pytest

from ftccad_engine.kinds import START_BYTES, kind_of, split_mark

FIXTURE = Path(__file__).parents[2] / "protocol" / "fixtures" / "cad" / "kinds.json"
ROWS = json.loads(FIXTURE.read_text())


@pytest.mark.parametrize("row", ROWS, ids=[row["name"] for row in ROWS])
def test_the_kind_is_told_by_the_content(row):
    assert kind_of(row["start"].encode("latin-1"), row["size"]) == row["kind"]


def test_only_the_start_of_a_big_file_is_needed():
    text = b"# comment\n" * 100 + b"v 0 0 0\n" * 100_000
    assert kind_of(text[:START_BYTES], len(text)) == "obj"  # the last line of the start is cut


@pytest.mark.parametrize("start, unit, rest", [
    (b"FTCCAD-UNITS in\nsolid x", "in", b"solid x"),
    (b"FTCCAD-UNITS mm\nglTF", "mm", b"glTF"),
    (b"solid x", None, b"solid x"),
    (b"FTCCAD-UNITS furlong\nsolid x", None, b"FTCCAD-UNITS furlong\nsolid x"),
])
def test_the_mark_of_a_file_whose_units_were_picked(start, unit, rest):
    found, length = split_mark(start)
    assert (found, start[length:]) == (unit, rest)
