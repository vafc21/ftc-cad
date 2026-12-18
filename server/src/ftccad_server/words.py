"""The words for a window of a plan at FTC CAD's share: one place for the server's refusals and `limit`.

The app has the same words in app/src/lib/usage.ts. Both sides test them against
protocol/fixtures/words/share.json, so that a window has one name wherever Vlad reads it.
"""
from __future__ import annotations

from datetime import datetime, timedelta

_WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_NAMED = {"week": "this week", "month": "this month", "day": "today"}
OTHER = "one of its limits"   # a window the plan gives no name


def moment(at: datetime, now: datetime) -> str:
    """In now's time zone, as the app writes it: "15:10", "Mon 9:00", "Mon 28 Dec 9:00" or "1 Jan"."""
    then = at.astimezone(now.tzinfo)
    clock = f"{then.hour}:{then.minute:02d}"
    if then.date() == now.date():
        return clock
    date = f"{then.day} {_MONTHS[then.month - 1]}"
    if abs(at - now) >= timedelta(days=7):
        return date
    # "Mon 9:00" on a Monday would read as this morning.
    return f"{_WEEKDAYS[then.weekday()]}{' ' + date if then.weekday() == now.weekday() else ''} {clock}"


def window_words(window: str, end: str | None) -> str:
    """For a sentence, such as "this week" or "in the 5 hours until 15:10". `end`: the window's end, as
    `moment` writes it. Only the 5 hours name it: the others say "starts again" where they need it."""
    if window == "session":
        return "in the 5 hours" + (f" until {end}" if end else "")
    return _NAMED.get(window, f"in {OTHER}")


def used_up(share: int, name: str, window: str, end: str | None) -> str:
    """Such as "FTC CAD has used its 50% of Claude in the 5 hours until 15:10."."""
    return f"FTC CAD has used its {share}% of {name} {window_words(window, end)}."


def row_name(window: str, model: str | None, end: str | None) -> str:
    """A row of `ftccad-server limit`, such as "this week, Fable" or "5 hours, until 15:10" (spec 3.4)."""
    if window == "session":
        base = "5 hours" + (f", until {end}" if end else "")
    else:
        base = _NAMED.get(window, OTHER)
    return base + (f", {model}" if model else "")
