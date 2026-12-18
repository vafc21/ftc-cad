"""FTC CAD's share of each window of a plan (spec 2026-12-18, section 3).

The plans tell only how much of each window is used, by everyone. The server reads them before,
during and after FTC CAD's jobs and adds up the rises: that is FTC CAD's count. ShareBook is only the
counting: no clock and no I/O, the times and the readings are handed in. Share takes the readings
when they are needed and keeps the books in the store.
"""
from __future__ import annotations

import asyncio
import logging
import math
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, get_args

from .protocol import Refusal, Window
from .store import CLIS
from .usage import Limit

if TYPE_CHECKING:
    from .store import Store
    from .usage import Usage

log = logging.getLogger(__name__)

DEFAULT_SHARE = 50                    # percent of each window, until Vlad sets another
SAME_WINDOW = timedelta(minutes=10)   # reset times closer than this are one window: GPT's moves a little
READ_EVERY_S = 300     # a plan is read this often while a job of it runs, and once this long after the last
FRESH_S = 300          # an idle reading younger than this is the "before" of a job
BEFORE_WAIT_S = 20     # a job waits this long for its "before" reading; then it is refused
_EVER = datetime.min.replace(tzinfo=UTC)
_sleep = asyncio.sleep   # tests put a stand-in clock here


@dataclass(frozen=True)
class WindowCount:
    window: Window
    model: str | None        # None: for all models
    used: float              # FTC CAD's count, in percent of the window
    resets_at: str | None    # UTC, ISO 8601; None: it does not start again by time


@dataclass
class _Window:
    used: float              # FTC CAD's count
    last: float              # the plan's last reading of this window
    resets_at: str | None


class ShareBook:
    """The counts of one plan. A window is (window, model)."""

    def __init__(self, saved: dict | None = None):
        """Raises ValueError, KeyError or TypeError if `saved` is not what `saved()` gives."""
        self._windows: dict[tuple[str, str | None], _Window] = {}
        self._last: tuple[datetime, bool] | None = None
        self._reported: list[tuple[str, str | None]] | None = None   # the windows of the last reading; None: all
        if saved:
            for row in _list(saved.get("windows", [])):
                key = _key(row["window"], row["model"])
                self._windows[key] = _Window(_number(row["used"]), _number(row["last"]), _moment(row["resets_at"]))
            if (last := saved.get("last_reading")) is not None:
                if not isinstance(last["idle"], bool) or last["at"] is None:
                    raise ValueError("not a last reading")
                self._last = (datetime.fromisoformat(_moment(last["at"])), last["idle"])
            if (reported := saved.get("reported")) is not None:
                self._reported = [_key(*_list(pair, 2)) for pair in _list(reported)]

    def add_reading(self, limits: list[Limit], at: datetime, counts: bool) -> None:
        """A reading of the plan taken at `at`. `counts`: a job of the plan ran since the reading
        before, so its rise is FTC CAD's. A window the reading leaves out keeps what it had."""
        for limit in limits:
            key = (limit.window, limit.model)
            known = self._windows.get(key)
            if known is None or _new_window(known.resets_at, limit.resets_at, at):
                # A window that starts again during a job: its whole new reading is FTC CAD's, the safe side.
                self._windows[key] = _Window(limit.used_percent if counts else 0, limit.used_percent, limit.resets_at)
                continue
            if counts and limit.used_percent > known.last:   # a fall adds nothing
                known.used = _even(known.used + limit.used_percent - known.last)
            known.last = limit.used_percent
            if limit.resets_at is not None:   # it may have moved a little
                known.resets_at = limit.resets_at
        self._last = (at, not counts)
        self._reported = [(limit.window, limit.model) for limit in limits]

    def counts(self, at: datetime) -> list[WindowCount]:
        """FTC CAD's count of each window at `at`: 0 for one whose reset time has come."""
        return [WindowCount(window, model, 0 if _passed(known.resets_at, at) else known.used, known.resets_at)
                for (window, model), known in self._windows.items()]

    def current(self, at: datetime) -> list[WindowCount]:
        """The counts of the windows in the last reading: only those may refuse a job. A window the
        plan does not report has no share (spec 3.1); its count is kept for when it comes back."""
        if self._reported is None:
            return self.counts(at)
        return [count for count in self.counts(at) if (count.window, count.model) in self._reported]

    def last_reading(self) -> tuple[datetime, bool] | None:
        """When the last reading was taken, and whether no job of the plan ran since the one before."""
        return self._last

    def saved(self) -> dict:
        """JSON-safe: what `ShareBook(saved)` takes back."""
        return {"windows": [{"window": window, "model": model, "used": known.used, "last": known.last,
                             "resets_at": known.resets_at}
                            for (window, model), known in self._windows.items()],
                "last_reading": None if self._last is None
                else {"at": self._last[0].isoformat(), "idle": self._last[1]},
                "reported": None if self._reported is None else [list(key) for key in self._reported]}


def refusal(cli: str, model: str, share: int, counts: list[WindowCount]) -> Refusal | None:
    """Why a job on `model` may not start, or None. Windows for all models and for `model` count;
    of those at the share, the refusal names the one that starts again last."""
    if share >= 100:   # no share of its own: only the plan's own limit stops jobs
        return None
    if share <= 0:
        return Refusal(kind="share_used", cli=cli, share=0)
    used_up = [count for count in counts if count.model in (None, model) and count.used >= share]
    if not used_up:
        return None
    last = max(used_up, key=_starts_again)
    return Refusal(kind="share_used", cli=cli, share=share, window=last.window, model=last.model,
                   used=shown(last.used), resets_at=last.resets_at)


def shown(count: float) -> int:
    """Whole percent, as the plans write theirs."""
    return math.floor(count)


def _starts_again(count: WindowCount) -> tuple[bool, datetime | None]:
    """Sorts later windows after earlier ones; one that never starts again by time is the last."""
    if count.resets_at is None:
        return (True, None)
    return (False, datetime.fromisoformat(count.resets_at))


def _new_window(known: str | None, new: str | None, at: datetime) -> bool:
    """Whether a reading at `at` with reset time `new` is of another window than the one known. A
    reset time that is not known says nothing: a window without one never starts again by time."""
    if _passed(known, at):
        return True
    if known is None or new is None:
        return False
    return abs(datetime.fromisoformat(new) - datetime.fromisoformat(known)) >= SAME_WINDOW


def _passed(resets_at: str | None, at: datetime) -> bool:
    return resets_at is not None and datetime.fromisoformat(resets_at) <= at


def _list(value: object, length: int | None = None) -> list:
    if not isinstance(value, list) or (length is not None and len(value) != length):
        raise ValueError("not a list")
    return value


def _key(window: object, model: object) -> tuple[str, str | None]:
    if window not in get_args(Window) or not (model is None or isinstance(model, str)):
        raise ValueError("not a window")
    return window, model


def _number(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError("not a number")
    return value


def _moment(value: object) -> str | None:
    """None, or a time with its zone, as the plans' readings give."""
    if value is None:
        return None
    if not isinstance(value, str) or datetime.fromisoformat(value).tzinfo is None:
        raise ValueError("not a time")
    return value


def _even(count: float) -> float:
    """Sums of percents like 0.1 + 0.2 should not end a hair under a whole number and miss the share."""
    return round(count, 6)


# ---- the readings: before, during and after a plan's jobs ----

@dataclass
class _Plan:
    book: ShareBook
    counting: bool = False               # a job ran since the last good reading that ended the counting:
                                         # the rise of the next good reading is FTC CAD's
    running: int = 0                     # jobs of the plan that run now
    ends_from: datetime | None = None    # a good reading started from then on, with no job running, ends
                                         # the counting; None: not yet (a job runs, or the late reading is to come)
    timer: asyncio.Task | None = None    # the reading every READ_EVERY_S, or the late one


class Share:
    """FTC CAD's share of each plan, kept in the store. A reading counts its rise if a job of the plan
    ran at any moment since the good reading before it. While jobs of a plan run it is read every
    READ_EVERY_S; after the last ends, Usage.job_ended takes the "after" reading and this the late one
    READ_EVERY_S later, because a plan can show its use late. A failed reading changes nothing, so its
    rise is counted at the next good one."""

    def __init__(self, store: Store, usage: Usage, now: Callable[[], datetime] = lambda: datetime.now(UTC)):
        self._store, self._usage, self._now = store, usage, now
        self._closed = False
        self._plans = {cli: self._load(cli) for cli in CLIS}

    def answer(self, cli: str, limits: list[Limit], at: datetime) -> None:
        """Usage's on_answer: a good reading of the plan, from a check that started at `at`."""
        plan = self._plans.get(cli)
        if plan is None or not limits:
            return
        plan.book.add_reading(limits, at, plan.counting)
        if plan.counting and plan.running == 0 and plan.ends_from is not None and at >= plan.ends_from:
            plan.counting, plan.ends_from = False, None
        self._save(cli)

    def percent(self, cli: str) -> int:
        """Read from the store every time: a change needs no restart."""
        return self._store.get_share(cli)

    def known_refusal(self, cli: str, model: str) -> Refusal | None:
        """From the saved counts; never waits. `model` is the id as the plan's limits name it."""
        return self._refusal(cli, model, self.percent(cli))

    async def before_job(self, cli: str, model: str) -> Refusal | None:
        """Whether a job may start, with a "before" reading if one is needed; it may wait BEFORE_WAIT_S."""
        share = self.percent(cli)
        if share >= 100 or share <= 0:   # no share of its own, or none at all: no reading is needed
            return self._refusal(cli, model, share)
        if not self._usage.can_ask(cli):   # nothing a job uses could be counted
            return Refusal(kind="share_unknown", cli=cli, share=share)
        plan = self._plans[cli]
        if not self._recent(plan):
            # Not being counted: no job ran since the mark was cleared, so a check that started in the last
            # FRESH_S is idle, also one that runs now (spec 3.2). Being counted: only a new one will do.
            since = None if plan.counting else self._now() - timedelta(seconds=FRESH_S)
            if await self._usage.fresh(cli, BEFORE_WAIT_S, since=since) is None:
                return Refusal(kind="share_unknown", cli=cli, share=share)
        return self._refusal(cli, model, share)

    def job_started(self, cli: str) -> None:
        plan = self._plans[cli]
        plan.running += 1
        plan.counting, plan.ends_from = True, None
        if plan.running == 1:
            self._timer(plan, self._every(cli))
        self._save(cli)   # a restart now still counts what the job used

    def job_ended(self, cli: str) -> None:
        plan = self._plans[cli]
        if plan.running == 0:
            return
        plan.running -= 1
        if plan.running == 0:
            self._timer(plan, self._late(cli))

    def plans(self) -> dict[str, dict]:
        """For GET /usage: {cli: {"share": int, "counts": [WindowCount]}}, the windows the plan reports."""
        now = self._now()
        return {cli: {"share": self.percent(cli), "counts": plan.book.current(now)} for cli, plan in self._plans.items()}

    async def close(self) -> None:
        """Stops the timers. What is counted is saved already."""
        self._closed = True
        timers = [plan.timer for plan in self._plans.values() if plan.timer is not None]
        for timer in timers:
            timer.cancel()
        await asyncio.gather(*timers, return_exceptions=True)

    # ---- inside ----

    def _load(self, cli: str) -> _Plan:
        try:
            saved = self._store.load_book(cli)   # raises too if the row is not JSON
            if saved is not None and not isinstance(saved, dict):
                raise ValueError("not a book")
            counting = False if saved is None else saved.get("counting", False)
            if not isinstance(counting, bool):
                raise ValueError("not a mark")
            plan = _Plan(ShareBook(saved), counting)
        except Exception as error:   # the safe side: what the plan shows now counts as FTC CAD's
            log.warning("the saved counts of FTC CAD's share of %s could not be read (%s); they start again, "
                        "and the next reading of the plan counts whole", cli, type(error).__name__)
            return _Plan(ShareBook(), counting=True, ends_from=_EVER)
        if counting:   # the jobs ended with the server: one more reading READ_EVERY_S from now, as after a job
            try:
                asyncio.get_running_loop()
                self._timer(plan, self._late_of(plan, cli))
            except RuntimeError:   # no loop: the first reading from then on ends the counting
                plan.ends_from = self._now() + timedelta(seconds=READ_EVERY_S)
        return plan

    def _save(self, cli: str) -> None:
        plan = self._plans[cli]
        self._store.save_book(cli, {**plan.book.saved(), "counting": plan.counting})

    def _recent(self, plan: _Plan) -> bool:
        """Whether the last reading can stand for the "before" one. While the plan is being counted
        any job's use is counted anyway, if the readings every READ_EVERY_S still come."""
        last = plan.book.last_reading()
        if last is None:
            return False
        at, idle = last
        age = self._now() - at
        if age < timedelta(0):   # the clock went back: it says nothing
            return False
        if plan.counting:
            return age < timedelta(seconds=READ_EVERY_S + FRESH_S)
        return idle and age < timedelta(seconds=FRESH_S)

    def _refusal(self, cli: str, model: str, share: int) -> Refusal | None:
        return refusal(cli, model, share, self._plans[cli].book.current(self._now()))

    def _timer(self, plan: _Plan, work) -> None:
        if plan.timer is not None:
            plan.timer.cancel()
        if self._closed:
            work.close()
            plan.timer = None
            return
        plan.timer = asyncio.ensure_future(work)

    async def _every(self, cli: str) -> None:
        while True:
            await _sleep(READ_EVERY_S)
            self._usage.check_soon(cli)

    def _late(self, cli: str):
        return self._late_of(self._plans[cli], cli)

    async def _late_of(self, plan: _Plan, cli: str) -> None:
        await _sleep(READ_EVERY_S)
        plan.ends_from = self._now()   # a check that starts now is after every job and their late use
        self._usage.check_soon(cli)
