"""FTC CAD's share of each plan window: the counting core. The clock is plain datetimes."""
import json
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from ftccad_server.protocol import Refusal
from ftccad_server.share import DEFAULT_SHARE, SAME_WINDOW, ShareBook, WindowCount, refusal, shown
from ftccad_server.usage import Limit

T0 = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)
MON = "2026-12-21T14:00:00+00:00"   # the week starts again
TUE = "2026-12-22T13:00:00+00:00"
SESSION_END = "2026-12-18T15:10:00+00:00"


def at(minutes):
    return T0 + timedelta(minutes=minutes)


def iso(moment):
    return moment.isoformat(timespec="seconds")


def week(used, resets_at=MON, model=None):
    return Limit("week", model, used, resets_at)


def book_of(*readings):
    """readings: (minutes, [Limit], counts)."""
    book = ShareBook()
    for minutes, limits, counts in readings:
        book.add_reading(limits, at(minutes), counts)
    return book


def used_now(book, minutes, window="week", model=None):
    [count] = [c for c in book.counts(at(minutes)) if (c.window, c.model) == (window, model)]
    return count.used


def test_the_defaults():
    assert DEFAULT_SHARE == 50
    assert SAME_WINDOW == timedelta(minutes=10)


# ---- counting ----

def test_a_counted_rise_adds_and_an_idle_one_does_not():
    book = book_of((0, [week(30)], False), (5, [week(33)], True), (10, [week(35)], False))
    assert used_now(book, 11) == 3


def test_two_jobs_at_once_are_counted_once():
    book = book_of((0, [week(20)], False), (5, [week(26)], True), (10, [week(31)], True), (15, [week(32)], True))
    assert used_now(book, 16) == 12


def test_a_reading_that_falls_adds_nothing():
    book = book_of((0, [week(30)], False), (5, [week(28)], True))
    assert used_now(book, 6) == 0
    book.add_reading([week(31)], at(10), True)   # the rise from the lower reading counts
    assert used_now(book, 11) == 3


def test_a_window_that_starts_again_by_time_is_0():
    ends = iso(at(30))
    book = book_of((0, [week(30, ends)], False), (5, [week(40, ends)], True))
    assert used_now(book, 29) == 10
    assert used_now(book, 30) == 0
    assert used_now(book, 31) == 0


def test_a_new_reset_time_starts_the_window_again_and_counts_its_whole_reading():
    book = book_of((0, [week(40)], False), (5, [week(40)], True), (10, [week(3, TUE)], True))
    assert book.counts(at(11)) == [WindowCount("week", None, 3, TUE)]


def test_a_window_whose_reset_time_passed_starts_again_at_0_when_idle():
    ends = iso(at(30))
    book = book_of((0, [week(30, ends)], False), (5, [week(40, ends)], True), (35, [week(2, TUE)], False))
    assert used_now(book, 36) == 0
    book.add_reading([week(6, TUE)], at(40), True)
    assert used_now(book, 41) == 4


def test_a_reset_time_that_moves_by_2_minutes_is_the_same_window():
    moved = iso(datetime.fromisoformat(MON) + timedelta(minutes=2))
    book = book_of((0, [week(30)], False), (5, [week(35, moved)], True))
    assert book.counts(at(6)) == [WindowCount("week", None, 5, moved)]


def test_a_reset_time_that_moves_by_10_minutes_is_a_new_window():
    moved = iso(datetime.fromisoformat(MON) + timedelta(minutes=10))
    book = book_of((0, [week(30)], False), (5, [week(35, moved)], True))
    assert book.counts(at(6)) == [WindowCount("week", None, 35, moved)]
    book = book_of((0, [week(30)], False), (5, [week(35, moved)], False))
    assert book.counts(at(6)) == [WindowCount("week", None, 0, moved)]


def test_a_window_without_a_reset_time_never_starts_again_by_time():
    book = book_of((0, [week(30, None)], False), (5, [week(40, None)], True))
    assert used_now(book, 60 * 24 * 365) == 10
    book.add_reading([week(41, None)], at(60 * 24 * 365), True)
    assert used_now(book, 60 * 24 * 365 + 1) == 11


def test_a_reading_without_its_reset_time_is_the_same_window():
    book = book_of((0, [week(30)], False), (5, [week(35, None)], True), (10, [week(36)], True))
    assert book.counts(at(11)) == [WindowCount("week", None, 6, MON)]


def test_a_rise_after_failed_readings_is_still_counted():
    book = book_of((0, [week(30)], False), (5, [week(30)], True))
    # the readings at 10, 15 and 20 failed: nothing reached the book
    book.add_reading([week(37)], at(25), True)
    assert used_now(book, 26) == 7


def test_windows_are_counted_apart_by_window_and_model():
    book = book_of((0, [week(30), week(10, model="fable"), Limit("session", None, 5, SESSION_END)], False),
                   (5, [week(33), week(18, model="fable"), Limit("session", None, 9, SESSION_END)], True))
    assert book.counts(at(6)) == [WindowCount("week", None, 3, MON), WindowCount("week", "fable", 8, MON),
                                  WindowCount("session", None, 4, SESSION_END)]


def test_a_window_missing_from_a_reading_keeps_its_count():
    book = book_of((0, [week(30), week(10, model="fable")], False), (5, [week(33), week(18, model="fable")], True),
                   (10, [week(34)], True))
    assert used_now(book, 11) == 4
    assert used_now(book, 11, model="fable") == 8


def test_last_reading_says_when_and_whether_it_was_idle():
    assert ShareBook().last_reading() is None
    book = book_of((0, [week(30)], False))
    assert book.last_reading() == (at(0), True)
    book.add_reading([week(31)], at(5), True)
    assert book.last_reading() == (at(5), False)


# ---- refusing ----

CLAUDE = [WindowCount("week", None, 50, MON), WindowCount("week", "fable", 10, MON),
          WindowCount("session", None, 4, SESSION_END)]


def test_a_fable_job_is_refused_by_claudes_week_though_fables_week_is_not_used():
    assert refusal("claude", "fable", 50, CLAUDE) == Refusal(
        kind="share_used", cli="claude", share=50, window="week", model=None, used=50, resets_at=MON)


def test_an_opus_job_is_not_refused_by_fables_week():
    counts = [WindowCount("week", None, 31, MON), WindowCount("week", "fable", 50, MON)]
    assert refusal("claude", "opus", 50, counts) is None
    assert refusal("claude", "fable", 50, counts) == Refusal(
        kind="share_used", cli="claude", share=50, window="week", model="fable", used=50, resets_at=MON)


def test_the_refusal_names_the_window_that_starts_again_last():
    counts = [WindowCount("session", None, 60, SESSION_END), WindowCount("week", None, 55, MON),
              WindowCount("week", "fable", 51, TUE)]
    assert refusal("claude", "fable", 50, counts).window == "week"
    assert refusal("claude", "fable", 50, counts).model == "fable"
    assert refusal("claude", "opus", 50, counts).resets_at == MON
    never = [*counts, WindowCount("other", None, 50, None)]
    assert refusal("claude", "fable", 50, never) == Refusal(
        kind="share_used", cli="claude", share=50, window="other", model=None, used=50, resets_at=None)


def test_share_0_refuses_and_share_100_never_does():
    assert refusal("codex", "gpt-6.2-sol", 0, []) == Refusal(kind="share_used", cli="codex", share=0)
    full = [WindowCount("week", None, 100, MON)]
    assert refusal("codex", "gpt-6.2-sol", 100, full) is None


def test_a_count_under_the_share_is_not_refused():
    assert refusal("claude", "opus", 50, [WindowCount("week", None, 49.9, MON)]) is None


def test_a_count_over_the_share_is_shown_as_it_is():
    counts = [WindowCount("week", None, 52.4, MON)]
    assert refusal("claude", "opus", 50, counts) == Refusal(
        kind="share_used", cli="claude", share=50, window="week", model=None, used=52, resets_at=MON)
    assert shown(52.4) == 52
    assert shown(52.9) == 52
    assert shown(0) == 0


def test_a_used_up_window_without_a_reset_time_refuses_with_none():
    counts = [WindowCount("week", None, 50, None)]
    found = refusal("claude", "opus", 50, counts)
    assert found.kind == "share_used"
    assert found.resets_at is None


def test_a_window_that_started_again_does_not_refuse():
    ends = iso(at(30))
    book = book_of((0, [week(0, ends)], False), (5, [week(60, ends)], True))
    assert refusal("claude", "opus", 50, book.counts(at(10))) is not None
    assert refusal("claude", "opus", 50, book.counts(at(30))) is None


def test_a_refusal_holds_only_what_it_may():
    for bad in ({"share": 101}, {"share": -1}, {"cli": "gemini"}, {"kind": "tired"}, {"used": -1},
                {"window": "year"}, {"share": "50"}):
        with pytest.raises(ValidationError):
            Refusal(**{"kind": "share_used", "cli": "claude", "share": 50, **bad})
    assert Refusal(kind="share_unknown", cli="codex", share=50).window is None


# ---- saving ----

def test_the_book_comes_back_the_same_from_saved():
    book = book_of((0, [week(30), week(10, model="fable"), Limit("session", None, 5, None)], False),
                   (5, [week(33.5), week(18, model="fable"), Limit("session", None, 9, None)], True))
    again = ShareBook(json.loads(json.dumps(book.saved())))
    assert again.counts(at(6)) == book.counts(at(6))
    assert again.last_reading() == book.last_reading()
    for copy in (book, again):   # the last readings came back too
        copy.add_reading([week(36), Limit("session", None, 9, None)], at(10), True)
    assert again.counts(at(11)) == book.counts(at(11))
    assert again.saved() == book.saved()


def test_an_empty_book_comes_back_empty():
    again = ShareBook(json.loads(json.dumps(ShareBook().saved())))
    assert again.counts(at(0)) == []
    assert again.last_reading() is None
