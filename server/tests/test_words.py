"""The window words are the same in the server's refusals, in `limit` and in the app (app/src/lib/usage.test.ts
reads the same file)."""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from ftccad_server.jobs import refusal_text
from ftccad_server.protocol import Refusal
from ftccad_server.words import row_name, used_up, window_words

WORDS = json.loads((Path(__file__).resolve().parents[2] / "protocol" / "fixtures" / "words" / "share.json")
                   .read_text(encoding="utf-8"))
HERE = timezone(timedelta(hours=1))
NOW = datetime(2026, 12, 18, 10, 0, tzinfo=HERE)   # a Friday


@pytest.mark.parametrize("case", WORDS["windows"], ids=lambda case: f"{case['window']}-{case['end']}")
def test_a_window_has_the_same_words_as_in_the_app(case):
    assert window_words(case["window"], case["end"]) == case["words"]


@pytest.mark.parametrize("case", WORDS["used_up"], ids=lambda case: case["text"])
def test_a_used_up_share_reads_as_in_the_app(case):
    assert used_up(case["share"], case["name"], case["window"], case["end"]) == case["text"]


def test_the_refusal_names_the_end_of_the_5_hours_in_the_servers_time():
    labels = {"claude": "Claude", "codex": "GPT", "fable": "Fable"}
    ends = datetime(2026, 12, 18, 15, 10, tzinfo=HERE).astimezone(timezone.utc).isoformat()
    refusal = Refusal(kind="share_used", cli="claude", share=50, window="session", used=50, resets_at=ends)
    assert refusal_text(refusal, labels, NOW) == "FTC CAD has used its 50% of Claude in the 5 hours until 15:10."
    no_end = Refusal(kind="share_used", cli="claude", share=50, window="session", used=50)
    assert refusal_text(no_end, labels, NOW) == "FTC CAD has used its 50% of Claude in the 5 hours."
    other = Refusal(kind="share_used", cli="claude", share=50, window="other", used=50, resets_at=ends)
    assert refusal_text(other, labels, NOW) == "FTC CAD has used its 50% of Claude in one of its limits."


def test_the_rows_of_limit_name_the_same_windows():
    assert row_name("week", None, "Mon 9:00") == "this week"
    assert row_name("week", "Fable", "Mon 9:00") == "this week, Fable"
    assert row_name("session", None, "15:10") == "5 hours, until 15:10"
    assert row_name("session", None, None) == "5 hours"
    assert row_name("other", None, None) == "one of its limits"
    assert row_name("day", None, "9:00") == "today"
