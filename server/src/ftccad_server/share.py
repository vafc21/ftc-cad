"""FTC CAD's share of each window of a plan (spec 2026-12-18, section 3).

The plans tell only how much of each window is used, by everyone. The server reads them before,
during and after FTC CAD's jobs and adds up the rises: that is FTC CAD's count. This file is only the
counting: no clock and no I/O. The times and the readings are handed in.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta

from .protocol import Refusal, Window
from .usage import Limit

DEFAULT_SHARE = 50                    # percent of each window, until Vlad sets another
SAME_WINDOW = timedelta(minutes=10)   # reset times closer than this are one window: GPT's moves a little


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
        self._windows: dict[tuple[str, str | None], _Window] = {}
        self._last: tuple[datetime, bool] | None = None
        if saved:
            for row in saved.get("windows", []):
                self._windows[(row["window"], row["model"])] = _Window(row["used"], row["last"], row["resets_at"])
            if (last := saved.get("last_reading")) is not None:
                self._last = (datetime.fromisoformat(last["at"]), last["idle"])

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

    def counts(self, at: datetime) -> list[WindowCount]:
        """FTC CAD's count of each window at `at`: 0 for one whose reset time has come."""
        return [WindowCount(window, model, 0 if _passed(known.resets_at, at) else known.used, known.resets_at)
                for (window, model), known in self._windows.items()]

    def last_reading(self) -> tuple[datetime, bool] | None:
        """When the last reading was taken, and whether no job of the plan ran since the one before."""
        return self._last

    def saved(self) -> dict:
        """JSON-safe: what `ShareBook(saved)` takes back."""
        return {"windows": [{"window": window, "model": model, "used": known.used, "last": known.last,
                             "resets_at": known.resets_at}
                            for (window, model), known in self._windows.items()],
                "last_reading": None if self._last is None
                else {"at": self._last[0].isoformat(), "idle": self._last[1]}}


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


def _even(count: float) -> float:
    """Sums of percents like 0.1 + 0.2 should not end a hair under a whole number and miss the share."""
    return round(count, 6)
