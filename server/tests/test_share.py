"""FTC CAD's share of each plan window: the counting core. The clock is plain datetimes."""
import asyncio
import json
import sqlite3
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from ftccad_server.protocol import Refusal
import ftccad_server.share as share_module
from ftccad_server.share import (BEFORE_WAIT_S, DEFAULT_SHARE, FRESH_S, READ_EVERY_S, SAME_WINDOW, Share, ShareBook,
                                 WindowCount, refusal, shown)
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


# ---- readings before, during and after a plan's jobs (Share) ----

class Clock:
    """A stand-in clock. Share's timers sleep on it, so a test moves time on by hand."""

    def __init__(self):
        self.at = T0
        self.sleepers = []   # (wakes at, future)

    def now(self):
        return self.at

    async def sleep(self, seconds):
        waking = asyncio.get_running_loop().create_future()
        self.sleepers.append((self.at + timedelta(seconds=seconds), waking))
        await waking

    async def advance(self, seconds):
        end = self.at + timedelta(seconds=seconds)
        while True:
            await settle()
            due = sorted(((when, n) for n, (when, waking) in enumerate(self.sleepers)
                          if when <= end and not waking.done()))
            if not due:
                break
            when, n = due[0]
            self.at = when
            self.sleepers.pop(n)[1].set_result(None)
        self.at = end
        await settle()


async def settle():
    for _ in range(10):
        await asyncio.sleep(0)


class StandIn:
    """A Usage whose readings are known: a check reads `plan` at once and hands it on."""

    def __init__(self, clock):
        self.clock = clock
        self.on_answer = lambda *_: None
        self.plan = {"claude": [week(20)], "codex": [week(5)]}   # what the plans say now
        self.answering = True      # False: every check fails
        self.asking = {"claude": True, "codex": True}
        self.checks = []           # (cli, minutes) of each check
        self.fresh_asked = []      # (cli, timeout)
        self.since = []            # what each fresh call took for its "since"

    def can_ask(self, cli):
        return self.asking[cli]

    def check_soon(self, cli):
        self.checks.append((cli, (self.clock.at - T0) / timedelta(minutes=1)))
        if self.answering and self.asking[cli]:
            self.on_answer(cli, list(self.plan[cli]), self.clock.at)

    async def fresh(self, cli, timeout, since=None):
        self.fresh_asked.append((cli, timeout))
        self.since.append(since)
        self.check_soon(cli)
        return list(self.plan[cli]) if self.answering and self.asking[cli] else None

    def times(self, cli="claude"):
        return [minutes for name, minutes in self.checks if name == cli]


class Rig:
    def __init__(self, store, monkeypatch):
        self.store, self.clock = store, Clock()
        monkeypatch.setattr(share_module, "_sleep", self.clock.sleep)
        self.usage = StandIn(self.clock)
        self.share = self.new_share()

    def new_share(self):
        share = Share(self.store, self.usage, now=self.clock.now)
        self.usage.on_answer = share.answer
        return share

    def used(self, cli="claude", window="week", model=None):
        [count] = [c for c in self.share.plans()[cli]["counts"] if (c.window, c.model) == (window, model)]
        return count.used


@pytest.fixture
async def rig(store, monkeypatch):
    rig = Rig(store, monkeypatch)
    yield rig
    await rig.share.close()
    await settle()
    assert not [task for task in asyncio.all_tasks() if task is not asyncio.current_task() and not task.done()]


def test_the_times():
    assert (READ_EVERY_S, FRESH_S, BEFORE_WAIT_S) == (300, 300, 20)


async def test_two_jobs_at_once_count_the_plans_rise_while_both_ran_plus_the_late_reading(rig):
    """Done means, spec 9: counted once, not twice."""
    rig.usage.plan["claude"] = [week(20)]
    assert await rig.share.before_job("claude", "opus") is None      # the "before" reading: 20
    rig.share.job_started("claude")
    rig.usage.plan["claude"] = [week(23)]
    await rig.clock.advance(300)                                      # 5 min: 23
    assert await rig.share.before_job("claude", "fable") is None     # being counted: no reading
    assert len(rig.usage.fresh_asked) == 1
    rig.share.job_started("claude")
    rig.usage.plan["claude"] = [week(30)]
    await rig.clock.advance(300)                                      # 10 min: 30
    rig.usage.plan["claude"] = [week(31)]
    rig.share.job_ended("claude")                                     # one of two
    rig.usage.check_soon("claude")                                    # as Usage.job_ended
    await rig.clock.advance(120)
    rig.usage.plan["claude"] = [week(33)]
    rig.share.job_ended("claude")                                     # the last: the "after" reading
    rig.usage.check_soon("claude")
    rig.usage.plan["claude"] = [week(35)]                             # shows late
    await rig.clock.advance(300)                                      # the late reading
    assert rig.used() == 15 == 35 - 20
    rig.usage.plan["claude"] = [week(40)]                             # Vlad's own chats
    await rig.clock.advance(3600)
    rig.usage.check_soon("claude")
    assert rig.used() == 15
    assert rig.usage.times() == [0, 5, 10, 10, 12, 17, 77]
    assert rig.store.load_book("claude") == {**rig.share._plans["claude"].book.saved(), "counting": False}


async def test_a_plan_is_read_every_5_minutes_while_a_job_runs_and_once_5_minutes_after(rig):
    rig.share.job_started("claude")
    await rig.clock.advance(22 * 60)
    rig.share.job_ended("claude")
    await rig.clock.advance(3 * 3600)
    assert rig.usage.times() == [5, 10, 15, 20, 27]
    assert rig.usage.times("codex") == []
    start = 22 + 180
    rig.share.job_started("claude")
    await rig.clock.advance(60)
    rig.share.job_ended("claude")
    rig.share.job_started("claude")      # before the late reading: there is none, the job is read every 5 minutes
    await rig.clock.advance(7 * 60)
    rig.share.job_ended("claude")
    await rig.clock.advance(3600)
    assert rig.usage.times()[5:] == [start + 6, start + 13]


async def test_a_recent_idle_reading_is_used_as_before(rig):
    rig.usage.check_soon("claude")
    await rig.clock.advance(299)
    assert await rig.share.before_job("claude", "opus") is None
    assert rig.usage.fresh_asked == [] and rig.usage.times() == [0]


async def test_an_old_reading_or_one_taken_during_a_job_needs_a_new_one(rig):
    rig.usage.check_soon("claude")
    await rig.clock.advance(300)
    assert await rig.share.before_job("claude", "opus") is None
    assert rig.usage.fresh_asked == [("claude", BEFORE_WAIT_S)]
    assert rig.usage.since == [at(5) - timedelta(seconds=FRESH_S)]   # Ruling K: a check of the last 5 minutes
    rig.share.job_started("claude")
    await rig.clock.advance(60)
    rig.share.job_ended("claude")
    await rig.clock.advance(300)                      # the late reading, counted
    await rig.clock.advance(10)
    assert await rig.share.before_job("claude", "opus") is None
    assert len(rig.usage.fresh_asked) == 2
    await rig.clock.advance(10)                       # that one was idle
    assert await rig.share.before_job("claude", "opus") is None
    assert len(rig.usage.fresh_asked) == 2


async def test_while_counting_a_reading_older_than_10_minutes_needs_a_new_one(rig):
    """The readings during a job failed: the counts are old."""
    assert await rig.share.before_job("claude", "opus") is None
    rig.share.job_started("claude")
    rig.usage.answering = False
    await rig.clock.advance(599)
    assert await rig.share.before_job("claude", "opus") is None
    assert len(rig.usage.fresh_asked) == 1
    await rig.clock.advance(1)
    assert await rig.share.before_job("claude", "opus") == Refusal(kind="share_unknown", cli="claude", share=50)
    assert rig.usage.since[-1] is None   # being counted: only a check that starts now will do


async def test_no_reading_within_20_seconds_refuses_with_share_unknown(rig):
    rig.usage.answering = False
    assert await rig.share.before_job("claude", "opus") == Refusal(kind="share_unknown", cli="claude", share=50)
    assert rig.usage.fresh_asked == [("claude", 20)]
    assert await rig.share.before_job("codex", "gpt") == Refusal(kind="share_unknown", cli="codex", share=50)


async def test_when_asking_used_the_plan_jobs_are_refused_until_a_restart(rig):
    rig.usage.check_soon("claude")      # a recent idle reading
    rig.usage.asking["claude"] = False
    assert await rig.share.before_job("claude", "opus") == Refusal(kind="share_unknown", cli="claude", share=50)
    rig.share.job_started("claude")     # also while the plan is being counted
    assert await rig.share.before_job("claude", "opus") == Refusal(kind="share_unknown", cli="claude", share=50)
    rig.share.job_ended("claude")
    assert rig.usage.fresh_asked == []
    assert await rig.share.before_job("codex", "gpt") is None


async def test_share_100_starts_without_a_reading_even_when_none_can_be_had(rig):
    rig.store.set_share("claude", 100)
    rig.usage.answering, rig.usage.asking["claude"] = False, False
    assert await rig.share.before_job("claude", "opus") is None
    assert rig.share.known_refusal("claude", "opus") is None
    assert rig.usage.fresh_asked == [] and rig.usage.checks == []


async def test_share_0_refuses_at_once(rig):
    rig.store.set_share("claude", 0)
    rig.usage.answering = False
    assert await rig.share.before_job("claude", "opus") == Refusal(kind="share_used", cli="claude", share=0)
    assert rig.share.known_refusal("claude", "opus") == Refusal(kind="share_used", cli="claude", share=0)
    assert rig.usage.fresh_asked == []


async def test_a_changed_share_counts_for_the_next_job_without_a_restart(rig):
    assert await rig.share.before_job("claude", "opus") is None      # 20
    rig.share.job_started("claude")
    rig.usage.plan["claude"] = [week(32)]
    await rig.clock.advance(300)
    rig.share.job_ended("claude")
    await rig.clock.advance(300)
    assert rig.used() == 12 and rig.share.percent("claude") == 50
    assert rig.share.known_refusal("claude", "opus") is None
    rig.store.set_share("claude", 10)
    assert rig.share.percent("claude") == 10
    expected = Refusal(kind="share_used", cli="claude", share=10, window="week", model=None, used=12, resets_at=MON)
    assert rig.share.known_refusal("claude", "opus") == expected
    assert await rig.share.before_job("claude", "opus") == expected
    rig.store.set_share("claude", 60)
    assert await rig.share.before_job("claude", "opus") is None
    assert rig.share.plans()["claude"]["share"] == 60 and rig.share.plans()["codex"]["share"] == 50


async def test_a_restart_while_counting_still_counts_the_next_rise(rig):
    """A new Share on the same store: the job died with the old server, but what it used counts."""
    assert await rig.share.before_job("claude", "opus") is None      # 20
    rig.share.job_started("claude")
    await rig.share.close()
    rig.usage.plan["claude"] = [week(26)]
    rig.share = rig.new_share()
    rig.usage.check_soon("claude")
    assert rig.used() == 6
    rig.usage.plan["claude"] = [week(28)]
    await rig.clock.advance(300)          # and one more 5 minutes later, as after a job
    assert rig.used() == 8
    rig.usage.plan["claude"] = [week(40)]
    rig.usage.check_soon("claude")
    assert rig.used() == 8
    assert rig.usage.times() == [0, 0, 5, 5]


async def test_a_failed_reading_leaves_the_rise_to_the_next_good_one(rig):
    """Ruling H: the mark is cleared only by a good reading."""
    assert await rig.share.before_job("claude", "opus") is None      # 20
    rig.share.job_started("claude")
    rig.usage.answering = False
    rig.usage.plan["claude"] = [week(29)]
    await rig.clock.advance(300)
    rig.share.job_ended("claude")
    await rig.clock.advance(3600)          # the late reading failed too
    rig.usage.answering = True
    rig.usage.check_soon("claude")
    assert rig.used() == 9
    rig.usage.plan["claude"] = [week(35)]
    rig.usage.check_soon("claude")
    assert rig.used() == 9


@pytest.mark.parametrize("saved", [
    [1, 2], "book", 5, {"windows": "bad"}, {"windows": [{"window": "week"}]},
    {"windows": [{"window": "week", "model": None, "used": "12", "last": 40, "resets_at": MON}]},
    {"windows": [{"window": "year", "model": None, "used": 12, "last": 40, "resets_at": MON}]},
    {"windows": [{"window": "week", "model": None, "used": 12, "last": 40, "resets_at": "Monday"}]},
    {"windows": [{"window": "week", "model": None, "used": float("nan"), "last": 40, "resets_at": MON}]},
    {"windows": [], "last_reading": {"at": "2026-12-18T12:00:00", "idle": True}},   # no time zone
    {"windows": [], "counting": "yes"},
    {"windows": [], "reported": [["week"]]},
])
async def test_a_saved_book_that_cannot_be_read_starts_empty_and_counts_the_next_reading_whole(
        rig, caplog, saved):
    """Ruling I: the safe side."""
    await rig.share.close()
    rig.store.save_book("claude", saved)
    caplog.clear()
    rig.share = rig.new_share()
    assert len([r for r in caplog.records if "claude" in r.getMessage()]) == 1
    assert rig.share.plans()["claude"]["counts"] == []
    rig.usage.plan["claude"] = [week(30)]
    assert await rig.share.before_job("claude", "opus") is None   # a reading first: 30, all FTC CAD's
    assert rig.usage.fresh_asked == [("claude", 20)]
    assert rig.used() == 30
    rig.usage.plan["claude"] = [week(33)]
    rig.usage.check_soon("claude")
    assert rig.used() == 30
    rig.usage.plan["claude"] = [week(60)]
    rig.store.set_share("claude", 25)
    assert rig.share.known_refusal("claude", "opus").used == 30
    assert ShareBook(rig.store.load_book("claude")).counts(at(1))[0].used == 30


async def test_a_saved_book_that_is_not_json_starts_empty_and_counts_the_next_reading_whole(rig, db_path, caplog):
    """Ruling I, also when the row itself can't be read: the server still starts."""
    await rig.share.close()
    rig.store.save_book("claude", ShareBook().saved())
    with sqlite3.connect(db_path) as db:
        db.execute("UPDATE share_books SET book='not JSON {' WHERE cli='claude'")
    db.close()
    caplog.clear()
    rig.share = rig.new_share()
    assert len([r for r in caplog.records if "claude" in r.getMessage()]) == 1
    assert rig.share.plans()["claude"]["counts"] == []
    rig.usage.plan["claude"] = [week(30)]
    assert await rig.share.before_job("claude", "opus") is None
    assert rig.used() == 30
    rig.usage.plan["claude"] = [week(33)]
    rig.usage.check_soon("claude")
    assert rig.used() == 30
    assert rig.store.load_book("claude")["counting"] is False


async def test_a_window_the_plan_no_longer_reports_does_not_refuse_but_keeps_its_count(rig):
    """Ruling J, spec 3.1: a window the plan does not report has no share."""
    fable = "claude-fable-5-2"
    rig.usage.plan["claude"] = [week(20), week(10, model=fable)]
    assert await rig.share.before_job("claude", fable) is None
    rig.share.job_started("claude")
    rig.usage.plan["claude"] = [week(22), week(60, model=fable)]
    await rig.clock.advance(300)
    assert rig.share.known_refusal("claude", fable).model == fable
    rig.usage.plan["claude"] = [week(23)]                              # Fable's line is gone
    await rig.clock.advance(300)
    assert rig.share.known_refusal("claude", fable) is None
    assert [(c.model, c.used) for c in rig.share.plans()["claude"]["counts"]] == [(None, 3)]
    rig.share.job_ended("claude")
    await rig.clock.advance(300)
    await rig.share.close()
    rig.share = rig.new_share()                                         # also after a restart
    assert rig.share.known_refusal("claude", fable) is None
    rig.usage.plan["claude"] = [week(23), week(60, model=fable)]       # back, idle: the count was kept
    rig.usage.check_soon("claude")
    assert rig.share.known_refusal("claude", fable).used == 50


async def test_every_answer_is_saved(rig):
    rig.usage.plan["codex"] = [week(7), Limit("session", None, 3, SESSION_END)]
    rig.usage.check_soon("codex")
    saved = rig.store.load_book("codex")
    assert saved["counting"] is False and ShareBook(saved).last_reading() == (T0, True)
    assert len(saved["windows"]) == 2


async def test_close_stops_the_timers(rig):
    rig.share.job_started("claude")
    rig.share.job_started("codex")
    rig.share.job_ended("codex")
    await rig.share.close()
    await rig.clock.advance(3600)
    assert rig.usage.checks == []


async def test_a_job_that_ends_without_one_running_changes_nothing(rig):
    rig.share.job_ended("claude")
    await rig.clock.advance(3600)
    assert rig.usage.checks == []
