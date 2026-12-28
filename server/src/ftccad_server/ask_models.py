"""Which models the installed programs have, for update.py. Both questions are free: no model runs.

The programs are run as their own users, in their empty folders and with the clean environment that run-cli gives
them. What they print is never shown: only our own words, and labels made from names in a form we know.
"""
from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path

from .adapters import EFFORTS, SMALLEST_LINES, ClaudeAdapter
from .models import Entry, ModelList, label_of, line_of, version_of
from .switch import Places, call

ASK_S = 60               # for one answer
SAFE_PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"   # as in run-cli


class Trouble(Exception):
    """Something could not be found out. In our own words, for the owner."""


def program_env(user: str, home: Path) -> list[str]:
    """What run-cli gives the programs, without a job's own part."""
    return [f"HOME={home}", f"USER={user}", f"LOGNAME={user}", f"PATH={SAFE_PATH}",
            "LANG=C.UTF-8", "LC_ALL=C.UTF-8", "DISABLE_AUTOUPDATER=1"]


def _ask(places: Places, cli: str, version: str, args: Sequence[str]) -> str:
    user = f"ftccad-{cli}"
    program = places.opt / cli / version / cli
    return call(["runuser", "-u", user, "--", "env", "-i", *program_env(user, places.homes / user), str(program), *args],
                ASK_S, places.opt / "empty" / cli)[1]


# ---- Claude Code: which model each name in the list means ----

def claude_labels(places: Places, version: str, listed: Mapping[str, str]) -> dict[str, str]:
    """{"opus": "Claude Opus 5.6"}: what this version runs for each name of `listed`, which has the labels until
    now. The smallest model is asked first: if a version should take the question for a message after all, that costs
    next to nothing, and nothing more is asked. Raises Trouble."""
    smallest_first = sorted(listed, key=lambda name: line_of(listed[name]) != SMALLEST_LINES["claude"])
    return {name: _claude_label(places, version, name, line_of(listed[name])) for name in smallest_first}


def _claude_label(places: Places, version: str, name: str, line: str) -> str:
    model = turns = None
    for printed in _ask(places, "claude", version, ClaudeAdapter().name_command(name)[1:]).splitlines():
        try:
            said = json.loads(printed)
        except (ValueError, RecursionError):
            continue
        if isinstance(said, dict) and said.get("type") == "system" and said.get("subtype") == "init":
            model = said.get("model")
        elif isinstance(said, dict) and said.get("type") == "result":
            turns = said.get("num_turns")
    if not isinstance(model, str) or turns is None:
        raise Trouble(f"does not say which model `{name}` means")
    if turns != 0:
        raise Trouble("used the plan to say which models it has")
    label = label_of(model)
    if label is None or line_of(label) != line:   # never another line of models in its place
        raise Trouble(f"runs {label or 'a model with an unknown name'} for `{name}`")
    return label


def newer(these: Mapping[str, str], than: Mapping[str, str]) -> dict[str, str]:
    """Of `these` labels by name, the ones with a newer version than `than` has for the same name."""
    return {name: label for name, label in these.items() if version_of(label) > version_of(than[name])}


# ---- Codex: the list of models that comes with its login ----

def newer_gpts(places: Places, now: ModelList) -> tuple[list[tuple[Entry, str]], list[str]]:
    """The models of the list that the login has in a newer version, as (entry, newer id), and what else the owner
    should know. Raises Trouble."""
    try:
        listed = json.loads(_ask(places, "codex", "current", ["debug", "models"]))["models"]
        known = {model["slug"]: model for model in listed if isinstance(model["slug"], str)}
    except (ValueError, KeyError, TypeError, RecursionError):
        raise Trouble("Codex's list of models could not be read") from None
    offered = [id for id, model in known.items() if _usable(model)]
    named = {upgrade["model"] for model in known.values()
             if isinstance(upgrade := model.get("upgrade"), dict) and isinstance(upgrade.get("model"), str)}
    found, notes = [], []
    for old in (entry for entry in now.models if entry.cli == "codex"):
        if usable := _newest_after(old.label, offered):
            found.append((old, usable))
        elif missing := _newest_after(old.label, named - set(known)):
            notes.append(f"A newer Codex is needed for {label_of(missing)}")
        elif old.id not in known:
            notes.append(f"{old.label} is no longer in the list of the ChatGPT login")
    return found, notes


def _newest_after(label: str, ids: Iterable[str]) -> str | None:
    """The newest of these GPT ids that is of the label's line and newer than it, or None."""
    same_line = [id for id in ids if (other := label_of(id)) and other.startswith("GPT-")
                 and line_of(other) == line_of(label) and version_of(other) > version_of(label)]
    return max(same_line, key=lambda id: version_of(label_of(id)), default=None)


def _usable(model: Mapping) -> bool:
    """Shown to the login's owner, and with the three speeds of the app."""
    levels = model.get("supported_reasoning_levels")
    speeds = {level.get("effort") for level in levels if isinstance(level, dict)} if isinstance(levels, list) else set()
    return model.get("visibility") == "list" and set(EFFORTS) <= speeds
