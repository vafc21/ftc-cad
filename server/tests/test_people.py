"""Positions, rights, codes and the team's words (Task 2 of people, invites and positions)."""
import json
import re
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest

from ftccad_server.people import (
    AI_OFF, ALPHABET, CLI_WORDS, LEAST, POSITIONS, SCREEN_WORDS, change_text, clean_name, code_hash,
    day_time, free_laptop_name, laptop_name_for, may, name_key, new_code, normalize_code,
    position_from_cli, refusal,
)

TEAM = json.loads((Path(__file__).resolve().parents[2] / "protocol" / "fixtures" / "words" / "team.json")
                  .read_text(encoding="utf-8"))


def test_a_new_code_has_three_groups_of_four_from_crockfords_alphabet():
    shape = r"[0-9A-HJKMNP-TV-Z]{4}(-[0-9A-HJKMNP-TV-Z]{4}){2}"
    codes = {new_code() for _ in range(1000)}
    assert len(codes) > 990
    assert all(re.fullmatch(shape, code) for code in codes)
    assert set("".join(codes).replace("-", "")) <= set(ALPHABET)


@pytest.mark.parametrize("typed", ["kd7f-qx3m-pw9t", "KD7F QX3M PW9T", "kd7fqx3mpw9t", " KD7F-QX3M-PW9T ",
                                   "KD7F-QX3M-PW9T,", "KD7F\u2013QX3M\u2013PW9T", "KD7F/QX3M/PW9T"])
def test_typing_a_code_is_forgiving(typed):
    assert normalize_code(typed) == "KD7FQX3MPW9T"


def test_o_is_zero_and_i_and_l_are_one():
    assert normalize_code("oil0-qx3m-pw9t") == "0110QX3MPW9T"


@pytest.mark.parametrize("typed", ["", "KD7F-QX3M-PW9", "KD7F-QX3M-PW9TX", "KD7F-QX3M-PW9U",
                                   "KD7F-QX3M-PW9\u017f", "KD7F-QX3M-PW9\u0131"])
def test_what_is_not_a_code_is_none(typed):
    assert normalize_code(typed) is None


def test_a_code_hash_is_sha256_hex():
    import hashlib
    assert code_hash("KD7FQX3MPW9T") == hashlib.sha256(b"KD7FQX3MPW9T").hexdigest()


def test_each_position_may_do_what_the_table_of_4_2_says():
    expected = {
        "none": set(),
        "builder": {"keep", "make_project", "use_ai"},
        "lead": {"keep", "make_project", "use_ai", "make_robot", "change_robot"},
        "mentor": {"keep", "make_project", "use_ai", "make_robot", "change_robot", "run_team"},
    }
    assert tuple(expected) == POSITIONS
    for position in POSITIONS:
        for right in LEAST:
            assert may(position, right) == (right in expected[position]), (position, right)


def test_change_robot_is_for_leads_and_mentors():
    assert not may("none", "change_robot")
    assert not may("builder", "change_robot")
    assert may("lead", "change_robot") and may("mentor", "change_robot")
    assert refusal("builder", "change_robot") == (
        "Mechanical leads and mentors can change the robot. Your position: Builder.")
    assert refusal("none", "change_robot") == (
        "Mechanical leads and mentors can change the robot. Your position: No position yet.")


def test_a_refusal_names_the_right_and_the_position():
    assert refusal("none", "keep") == "Builders and up can keep versions on the Jetson. Your position: No position yet."
    assert refusal("none", "make_project") == "Builders and up can make projects. Your position: No position yet."
    assert refusal("none", "use_ai") == "Builders and up can use the AI. Your position: No position yet."
    assert refusal("builder", "make_robot") == "Mechanical leads and mentors can make a robot project. Your position: Builder."
    assert refusal("lead", "run_team") == "Only mentors can change the team. Your position: Mechanical lead."
    assert AI_OFF == "The AI is off for you. A mentor can tell you why."


def test_positions_on_the_command_line():
    for word in ("lead", "mechanical-lead", "Mechanical Lead", "mechanical lead"):
        assert position_from_cli(word) == "lead"
    assert [position_from_cli(w) for w in ("none", "builder", "mentor")] == ["none", "builder", "mentor"]
    assert CLI_WORDS["lead"] == "mechanical lead" and SCREEN_WORDS["lead"] == "Mechanical lead"
    with pytest.raises(ValueError) as error:
        position_from_cli("boss")
    assert str(error.value) == "There is no position called boss. Use mentor, lead, builder or none."


def test_names_are_cleaned_and_compared_ignoring_case():
    assert name_key("  ZOË ") == name_key("zoë") == "zoë"
    assert name_key("Zoe\u0308") == name_key("Zoë")   # composed the same way first (NFC)
    assert name_key("Vla\u200bd") == name_key("\u200dVlad") == "vlad"
    assert clean_name("Sam\x1b[31m  Lee\n") == "Sam[31m Lee"
    assert clean_name("Zoe\u0308") == "Zo\u00eb"
    assert clean_name("  Sam ") == "Sam"
    assert clean_name("a" * 40) == "a" * 40
    with pytest.raises(ValueError, match="Use at most 40 characters for a name."):
        clean_name("a" * 41)
    with pytest.raises(ValueError, match="Type a name."):
        clean_name("   ")


def test_laptop_names():
    assert laptop_name_for("Sam") == "Sam's laptop"
    assert free_laptop_name("Sam's laptop", set()) == "Sam's laptop"
    assert free_laptop_name("Sam's laptop", {"Sam's laptop"}) == "Sam's laptop 2"
    assert free_laptop_name("Sam's laptop", {"Sam's laptop", "Sam's laptop 2"}) == "Sam's laptop 3"


@pytest.mark.parametrize("case", TEAM["changes"], ids=lambda case: f"{case['kind']}-{case['text'][:30]}")
def test_team_words_match_the_shared_fixture(case):
    assert change_text(case["kind"], case["by"], case["person"], case["detail"]) == case["text"]


@pytest.mark.parametrize("case", TEAM["codes"], ids=lambda case: repr(case["typed"]))
def test_codes_match_the_shared_fixture(case):
    assert normalize_code(case["typed"]) == case["normalized"]


def test_day_time_writes_the_day_out():
    zone = timezone(timedelta(hours=1))
    now = datetime(2026, 12, 19, 12, 0, tzinfo=zone)   # a Saturday
    assert day_time(datetime(2026, 12, 19, 9, 42, tzinfo=UTC), now) == "Saturday 10:42"
    assert day_time(datetime(2026, 12, 14, 9, 5, tzinfo=UTC), now) == "Monday 10:05"
    assert day_time(datetime(2026, 12, 12, 9, 42, tzinfo=UTC), now) == "12 Dec 10:42"
    assert day_time(datetime(2026, 12, 20, 9, 42, tzinfo=UTC), now) == "Sunday 10:42"   # when a code runs out
    assert day_time(datetime(2026, 12, 27, 9, 42, tzinfo=UTC), now) == "27 Dec 10:42"
