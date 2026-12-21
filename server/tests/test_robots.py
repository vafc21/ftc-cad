"""The robot list, a robot project's version: checked against the shared fixture protocol/fixtures/robot/docs.json,
which the app tests against too."""
import json
from pathlib import Path

import pytest

from ftccad_server import robots

DOCS = json.loads((Path(__file__).parents[2] / "protocol" / "fixtures" / "robot" / "docs.json").read_text("utf-8"))
UNREADABLE = "The server can't read this robot list. Update the app."


@pytest.mark.parametrize("case", DOCS["valid"], ids=[case["why"][:60] for case in DOCS["valid"]])
def test_every_valid_fixture_passes(case):
    assert robots.check_robot(json.dumps(case["doc"])) == case["doc"]
    assert robots.check_robot(json.dumps(case["doc"], ensure_ascii=False)) == case["doc"]


@pytest.mark.parametrize("case", DOCS["invalid"], ids=[case["why"][:60] for case in DOCS["invalid"]])
def test_every_invalid_fixture_is_refused(case):
    with pytest.raises(robots.BadRobot) as refused:
        robots.check_robot(case["source"])
    assert str(refused.value) == UNREADABLE


def test_empty_robot_is_exact():
    assert robots.EMPTY_ROBOT == '{"robot": 1, "items": []}'
    assert robots.check_robot(robots.EMPTY_ROBOT) == {"robot": 1, "items": []}
    assert robots.files_of({"robot": 1, "items": []}) == []
    assert robots.subsystems_of({"robot": 1, "items": []}) == []


def test_files_and_subsystems_of_a_list_each_once_in_list_order():
    example, _, twice, same_file, _ = (case["doc"] for case in DOCS["valid"])
    sha = example["items"][0]["file"]
    project = example["items"][1]["project"]
    assert robots.files_of(example) == [sha]
    assert robots.subsystems_of(example) == [(project, 7)]
    assert robots.files_of(twice) == [] and robots.subsystems_of(twice) == [(project, 7)]
    assert robots.files_of(same_file) == [sha] and robots.subsystems_of(same_file) == []


@pytest.mark.parametrize("source", [
    "[" * 100_000 + "]" * 100_000,                       # deeper than the parser goes
    '{"robot": 1, "items": [], "x": ' + "9" * 5000 + "}",   # more digits than Python reads into an int
    '{"robot": 1, "items": [{"id": "3f2b6c1e-8d4a-4e7b-9c2d-5a1f0e6b7c8d", "kind": "subsystem", '
    '"project": "c0a8e6f2-4b1d-4e3a-9f7c-2d5b8a1e6c40", "version": true, "name": "Intake", '
    '"at": [0, 0, 0], "turn": [0, 0, 0]}]}',             # true is not a version number
    '{"robot": 1, "items": [{"id": "{3f2b6c1e-8d4a-4e7b-9c2d-5a1f0e6b7c8d}", "kind": "file", '
    '"file": "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08", "name": "R", '
    '"at": [0, 0, 0], "turn": [0, 0, 0]}]}',             # a UUID in braces is still not the lower-case form
    '{"robot": 1, "items": [{"id": "3f2b6c1e-8d4a-4e7b-9c2d-5a1f0e6b7c8d", "kind": "file", '
    '"file": "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08", "name": "R", '
    '"at": [0, 0, ' + "9" * 400 + '], "turn": [0, 0, 0]}]}',   # a whole number too big for a float
    '{"robot": 1, "items": {}}',
    '{"robot": 1, "items": [7]}',
])
def test_odd_texts_are_refused_with_the_same_sentence(source):
    with pytest.raises(robots.BadRobot) as refused:
        robots.check_robot(source)
    assert str(refused.value) == UNREADABLE
