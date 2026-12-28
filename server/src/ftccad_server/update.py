"""`sudo ftccad-server update-models`: the Jetson moves to newer AI models by itself (main design, section 8).

ftccad-models.timer runs it every night, as root, because the programs and the list of models are root's. It looks at:

- Claude Code. The program itself decides which model `opus` means, so a newer model needs a newer program. The newest
  one is downloaded beside the installed one (claude_release.py: signature and SHA-256) and asked, for free, which
  model each name of the list means. Claude Code comes out almost daily: only if a name means a newer model now, or if
  the installed program no longer answers, does the newer program take its place. Otherwise it is removed again.
- Codex. Its list of models comes with the login. A newer version of a line takes the older one's place there. The
  Codex program itself is not updated here: GitHub's digests are not signed as Claude Code's manifest is, and a new
  Codex brings new features that a person has to look at (doctor fails for them). It says when there is a newer one.
- The scores, every 7 days and for every new model (board.py).

A new program or model counts only after doctor has passed on it (switch.py), a line of models is never replaced by
another line, and no score is carried over to a new version. What happened is one line in the log, and in state.json
for `--check`. FTCCAD_AUTO_UPDATE=0 in ftccad.env switches the nightly run off.

What the programs and pages say is never shown: only our own words, and labels made from names in a form we know.
"""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import shutil
import signal
import sys
import tempfile
from collections.abc import Callable, Iterator, Mapping, Sequence
from datetime import date, datetime, timedelta
from pathlib import Path

from .ask_models import Trouble, claude_labels, newer, newer_gpts
from .board import BOARD_URL, Board, BoardNotRead, read_board, with_scores
from .claude_release import RELEASES_URL, VERSION, NotGenuine, fetch, latest, number, remove
from .config import ConfigError
from .download import NotDownloaded, download
from .models import Entry, ModelList, label_of, newest_list
from .switch import Busy, Locked, NotPassed, Places, call, is_settled, lock, recover, save, switch

UNIT = "ftccad-models.service"
CODEX_RELEASE_URL = "https://api.github.com/repos/openai/codex/releases/latest"
BOARD_EVERY = timedelta(days=7)
LONGEST_WAIT = 7         # days between two tries of what keeps failing its checks: 1, 2, 4, 7, 7, ...
KEPT_CHANGES = 20


def _and(words: Sequence[str]) -> str:
    return " and ".join([", ".join(words[:-1]), words[-1]] if len(words) > 1 else words)


class Update:
    """One look at everything. `said` is what it has to tell."""

    def __init__(self, places: Places = Places(), releases_url: str = RELEASES_URL, board_url: str = BOARD_URL,
                 codex_release_url: str = CODEX_RELEASE_URL, today: Callable[[], date] = date.today):
        self.places, self.today = places, today
        self.releases_url, self.board_url, self.codex_release_url = releases_url, board_url, codex_release_url
        self.claude, self.codex = places.opt / "claude", places.opt / "codex"
        self.by_hand = False
        self.failed = False
        self.said: list[str] = []
        self._board: Board | None | str = None   # as read in this run, or why it could not be
        try:
            self.state = json.loads((places.state / "state.json").read_text())
            if not isinstance(self.state, dict):
                raise ValueError
        except (OSError, ValueError):   # nothing in it is needed: at worst something is looked at once more
            self.state = {}

    # ---- the nightly run ----

    def run(self, by_hand: bool = False) -> int:
        """Exit code 1 if something new did not pass its checks, or is not genuine."""
        self.by_hand = by_hand
        recover(self.places, start=True)
        self._end_what_was_cut_off()
        if not by_hand and (off := self.switched_off()):
            return self._end(off)
        for look in (self._look_at_claude, self._look_at_codex, self._look_at_codex_release, self._look_at_board):
            try:
                look()
            except (Trouble, NotDownloaded, BoardNotRead, ConfigError) as error:
                self._say(str(error))
            except NotGenuine as error:
                self.failed = True
                self._say(f"{error}, so it was not used")
            except OSError as error:   # a full disk, most likely; the server is back by now
                self.failed = True
                self._say(f"A file could not be written or read: {error.strerror}")
        return self._end("Nothing new.")

    def _end_what_was_cut_off(self) -> None:
        """A crash or power cut during a change counts as a failed check, or it could happen again every night."""
        if (trying := self.state.pop("trying", None)) is None:
            return
        if trying["is"] == self._what_is():   # it had passed, and only the word of it was lost
            self._changed(trying["done"])
        else:
            self._wait_longer(trying["key"])
            self._say(f"The last try of {trying['what']} was cut off before the checks had ended, so the version "
                      "before is back")

    def _what_is(self) -> list[str]:
        """What a change changes: the installed Claude Code and the labels of the list."""
        with contextlib.suppress(Trouble):
            return [self.installed_claude(), *(entry.label for entry in newest_list().models)]
        return []

    def _say(self, text: str) -> None:
        self.said.append(text if text.endswith(".") else text + ".")

    def _end(self, otherwise: str) -> int:
        if self.places.start.exists():   # recover has left it there
            self.failed = True
            self._say("The server did not start again. That is tried once more now, and every night. See: "
                      "journalctl -u ftccad-server -e")
        self.state |= {"at": _now(), "said": " ".join(self.said) or otherwise}
        print(self.state["said"], flush=True)   # first: a full disk can keep it from being saved
        try:
            self._save_state()
        except OSError as error:   # the next night then finds what was tried, and what became of it
            self.failed = True
            print(f"This could not be saved: {error.strerror}.", flush=True)
        return 1 if self.failed else 0

    def _save_state(self) -> None:
        save(self.places.state / "state.json", json.dumps(self.state, indent=2, ensure_ascii=False) + "\n")

    def switched_off(self) -> str | None:
        """Only 0 and 1 are known. A missing setting is on: an installed ftccad.env is never changed."""
        try:
            text = (self.places.etc / "ftccad.env").read_text()
        except OSError:
            text = ""
        values = re.findall(r"(?m)^[ \t]*(?:export[ \t]+)?FTCCAD_AUTO_UPDATE=[\"']?([^\"'\s#]*)", text)
        value = values[-1] if values else "1"
        if value in ("", "1"):
            return None
        if value == "0":
            return "Updates of the models are switched off (FTCCAD_AUTO_UPDATE=0 in /etc/ftccad/ftccad.env)."
        return "FTCCAD_AUTO_UPDATE in /etc/ftccad/ftccad.env must be 1 or 0. Until it is, nothing is updated."

    # ---- Claude Code ----

    def installed_claude(self) -> str:
        try:
            version = os.readlink(self.claude / "current")
        except OSError:
            version = ""
        if not VERSION.fullmatch(version):
            raise Trouble("Claude Code is not installed. Run install.sh again")
        return version

    def _look_at_claude(self) -> None:
        installed, now = self.installed_claude(), newest_list()
        listed = {entry.id: entry.label for entry in now.models if entry.cli == "claude"}
        try:
            here, silent = claude_labels(self.places, installed, listed), None
        except Trouble as why:
            here, silent = None, why
        if here is not None and (new := newer(here, listed)):   # the names mean newer models without a new program
            if not self._waits("names"):
                return self._change("claude", now, listed, new)
            here = listed   # what they mean now did not pass, so a newer program is measured by the list
        with tempfile.TemporaryDirectory(prefix=".new-", dir=self._clean_claude_folder()) as work:
            newest = latest(Path(work), self.releases_url)
            if number(newest) <= number(installed):
                if silent is not None:
                    raise Trouble(f"Claude Code {installed} {silent}, and there is no newer one")
                if old := newer(listed, here):
                    raise Trouble(f"Claude Code {installed} still runs {_and([here[name] for name in old])}, not "
                                  f"{_and(list(old.values()))} as the list says. Run install.sh again")
                return None
            if here is not None and not self.by_hand and self.state.get("looked_at") == newest:
                return None
            if self._waits("claude"):
                return None
            if (left := self.state.get("candidate")) not in (None, newest, installed):
                remove(self.claude, left)
            self.state["candidate"] = newest
            self._save_state()   # so that a later run removes it, whatever happens to this one
            fetch(newest, self.claude, Path(work), self.releases_url)
        try:
            there = claude_labels(self.places, newest, listed)
        except Trouble as why:
            self._drop(newest)
            return self._did_not_pass("claude", f"Claude Code {newest}", f"it {why}")
        if older := newer(listed, there):
            back = _and([there[name] for name in older])
            self._say(f"Claude Code {newest} would go back to {back}, so {installed} stays")
        elif not (new := newer(there, here or listed)) and (here is not None or self._answers(installed, listed)):
            self._say(f"Claude Code {newest} has the same models, so the tested {installed} stays")
        else:
            return self._change("claude", now, here or listed, new, newest)
        self._drop(newest)
        self.state["looked_at"] = newest
        return None

    def _clean_claude_folder(self) -> Path:
        """What a run that was cut off left of its downloads goes first."""
        for left in self.claude.glob(".new-*"):
            shutil.rmtree(left, ignore_errors=True)
        return self.claude

    def _drop(self, version: str) -> None:
        self.state.pop("candidate", None)
        remove(self.claude, version)

    def _answers(self, version: str, listed: Mapping[str, str]) -> bool:
        """Asked once more, before a program is replaced only because it did not answer."""
        try:
            claude_labels(self.places, version, listed)
        except Trouble:
            return False
        return True

    # ---- Codex ----

    def _look_at_codex(self) -> None:
        found, notes = newer_gpts(self.places, newest_list())
        for note in notes:
            self._say(note)
        for old, new in found:
            if not self._waits(new):
                self._change("codex", newest_list(), {old.id: old.label}, {old.id: new})

    def _look_at_codex_release(self) -> None:
        if note := self.codex_note():
            self._say(note)

    def codex_note(self) -> str | None:
        """Raises NotDownloaded."""
        with tempfile.TemporaryDirectory(prefix="ftccad-") as work:
            file = download(self.codex_release_url, Path(work) / "release.json", "The number of the newest Codex")
            text = file.read_text("utf-8", "replace")
        found = re.search(r'"tag_name": ?"rust-v(\d+\.\d+\.\d+)"', text)
        installed = self.installed_codex()
        if found is None or installed is None or number(found.group(1)) <= number(installed):
            return None
        return (f"Codex {found.group(1)} is out and this server has {installed}: newer GPT models may need it. "
                "It is updated by hand (deploy/jetson/versions.env)")

    def installed_codex(self) -> str | None:
        try:
            version = os.readlink(self.codex / "current")
        except OSError:
            return None
        return version if VERSION.fullmatch(version) else None

    # ---- the scores ----

    def _look_at_board(self) -> None:
        now = newest_list()
        if self._board is None and not self.by_hand and not self.board_is_due(now):
            return
        try:
            new = with_scores(now, self._read_board(), self.today())
        except (BoardNotRead, NotDownloaded) as why:
            self.state["board_failed"] = True
            self._say(f"The scores are still those of {now.scores_from.read_on}: {why}")
            return
        self.state.pop("board_failed", None)
        if new != now:
            save(self.places.models, new.text())
        if [entry.scores for entry in new.models] != [entry.scores for entry in now.models]:
            self._changed("New scores from BenchCAD.")

    def board_is_due(self, now: ModelList) -> bool:
        return bool(self.state.get("board_failed")) or self.today() - now.scores_from.read_on >= BOARD_EVERY

    def _read_board(self) -> Board:
        """Once in a run."""
        if self._board is None:
            try:
                with tempfile.TemporaryDirectory(prefix="ftccad-") as work:
                    page = download(self.board_url, Path(work) / "board.html", "the page of BenchCAD")
                    self._board = read_board(page.read_text("utf-8", "replace"))
            except (BoardNotRead, NotDownloaded) as why:
                self._board = str(why)
        if isinstance(self._board, str):
            raise BoardNotRead(self._board)
        return self._board

    # ---- a change ----

    def _change(self, cli: str, now: ModelList, before: Mapping[str, str], new: Mapping[str, str],
                version: str | None = None) -> None:
        """Puts newer models in the place of older ones, if doctor passes on them. `before` and `new` go by the ids in
        the list now: the labels until now, and Claude Code's new labels or Codex's new ids. A new model has the
        board's scores for exactly its label, or none: never the old model's."""
        def entry_now(old: Entry) -> Entry:
            if old.id not in new:
                return old
            id, label = (old.id, new[old.id]) if cli == "claude" else (new[old.id], label_of(new[old.id]))
            return old if label == old.label else Entry(cli=cli, id=id, label=label, is_new=True)

        entries = {old.id: entry_now(old) for old in now.models}
        models = now.model_copy(update={"models": list(entries.values())})
        with contextlib.suppress(BoardNotRead):   # _look_at_board says so
            models = with_scores(models, self._read_board(), self.today())
        doctor = ["--only", cli, *(arg for id in new for arg in ("--try", entries[id].id))]
        if version is not None:   # a new program: all of --live, for the lockdown
            doctor.insert(0, "--live")
        installed = self.installed_claude()
        what = _and([entries[id].label for id in new]) if new else f"Claude Code {version}"
        # What a failed try is remembered by. A newer program is another try than the installed one's new names.
        key = next(iter(new.values())) if cli == "codex" else "names" if version is None else "claude"
        done = [f"{entries[id].label} replaced {before[id]}" for id in new]
        if version is not None:
            done.append(f"Claude Code {version} replaced {installed}" + ("" if new else ", which no longer answered"))
        self.state["trying"] = {"key": key, "what": what, "done": f"{_and(done)}.",
                                "is": [version or installed, *(entry.label for entry in models.models)]}
        self._save_state()
        try:
            down = switch(self.places, models.text(), version, doctor)
        except Busy:
            del self.state["trying"]
            return self._say(f"The server was at work, so {what} waits for the next night")
        except NotPassed as why:
            del self.state["trying"]
            if version is not None:
                self._drop(version)
            runs = f"Claude Code {installed} runs it already in the place of {_and([before[id] for id in new])}"
            return self._did_not_pass(key, what, str(why), runs if key == "names" else None)
        del self.state["trying"]
        self.state.get("failed", {}).pop(key, None)
        if version is not None:
            self.state.pop("candidate", None)
            if (oldest := self.state.get("previous")) not in (None, version, installed):
                remove(self.claude, oldest)
            self.state["previous"] = installed   # kept, for a way back by hand
        self._changed(f"{_and(done)}." + (f" The server was down for {_minutes(down)}." if down else ""))
        return None

    def _changed(self, text: str) -> None:
        self._say(text)
        self.state["changes"] = [*self.state.get("changes", []), {"at": _now(), "text": text}][-KEPT_CHANGES:]
        self._save_state()

    def _did_not_pass(self, key: str, what: str, why: str, runs: str | None = None) -> None:
        """`runs`: said if the model before does not come back, because the installed program itself has changed."""
        self.failed = True
        again = self._wait_longer(key)
        reason = why.rstrip(".")
        self._say(f"{what} did not pass the checks" + (f": {reason}. {runs}, so look at it soon. " if runs else
                                                       f", so the version before stays: {reason}. ")
                  + f"Next try on {again}")

    def _wait_longer(self, key: str) -> date:
        """The day of the next try: tomorrow after the first failure, then later and later."""
        times = self.state.setdefault("failed", {}).get(key, {}).get("times", 0) + 1
        again = self.today() + timedelta(days=min(2 ** (times - 1), LONGEST_WAIT))
        self.state["failed"][key] = {"times": times, "again": again.isoformat()}
        return again

    def _waits(self, key: str) -> bool:
        again = self.waits_until(key)
        if again is None or self.by_hand:
            return False
        self._say(f"What failed its checks before is tried again on {again}")
        return True

    def waits_until(self, key: str) -> date | None:
        again = self.state.get("failed", {}).get(key, {}).get("again")
        return date.fromisoformat(again) if again and date.fromisoformat(again) > self.today() else None

    # ---- --check ----

    def check(self) -> int:
        """Says what there is, what happened, and what the next run would do. Changes and downloads nothing big."""
        now = newest_list()
        print(f"Models now: {_and([entry.label for entry in now.models])}.")
        print(f"Scores: BenchCAD, read on {now.scores_from.read_on}.")
        try:
            codex = self.installed_codex() or "not known"
            print(f"Programs: Claude Code {self.installed_claude()}, Codex {codex}.")
        except Trouble as why:
            print(f"{why}.")
        print(f"Last run, {_when(self.state['at'])}: {self.state['said']}" if "at" in self.state
              else "It has not run yet.")
        if changes := self.state.get("changes"):
            print("\nLast changes:")
            for change in changes[-5:]:
                print(f"  {_when(change['at'])}: {change['text']}")
        print("\nThe next run (every night at 04:30, or now: sudo ftccad-server update-models):")
        for line in self._plans(now):
            print(f"  {line}")
        return 0

    def _plans(self, now: ModelList) -> Iterator[str]:
        if off := self.switched_off():
            yield off + " By hand it still runs, and then:"
        try:
            yield self._plan_for_claude()
        except (Trouble, NotDownloaded, NotGenuine) as why:
            yield f"Claude: not known now. {why}."
        try:
            found, notes = newer_gpts(self.places, now)
            for old, new in found:
                again = self.waits_until(new)
                yield (f"GPT: tries {label_of(new)} in the place of {old.label}"
                       + (f", but not before {again}." if again else "."))
            yield from (f"GPT: {note}." for note in notes)
            if not found and not notes:
                yield "GPT: nothing new in the list of the ChatGPT login."
            if note := self.codex_note():
                yield f"{note}."
        except (Trouble, NotDownloaded) as why:
            yield f"GPT: not known now. {why}."
        yield ("Scores: reads them again." if self.board_is_due(now)
               else f"Scores: reads them again on {now.scores_from.read_on + BOARD_EVERY}.")

    def _plan_for_claude(self) -> str:
        installed = self.installed_claude()
        with tempfile.TemporaryDirectory(prefix="ftccad-") as work:
            newest = latest(Path(work), self.releases_url)
        if number(newest) <= number(installed):
            return f"Claude: nothing to do, {installed} is the newest Claude Code."
        if again := self.waits_until("claude"):
            return f"Claude: waits until {again}, because the last new version did not pass its checks."
        if self.state.get("looked_at") == newest:
            return f"Claude: nothing to do, Claude Code {newest} was looked at and is not needed."
        return (f"Claude: downloads Claude Code {newest} (about 350 MB), checks that it is Anthropic's, and asks it "
                f"for its models. Only if one is newer does it replace {installed}, after doctor has passed on it.")


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _when(iso: str) -> str:
    return f"{datetime.fromisoformat(iso):%d %b %Y %H:%M}"


def _minutes(seconds: float) -> str:
    minutes = round(seconds / 60)
    return f"{minutes} minutes" if minutes > 1 else "1 minute" if minutes else "a few seconds"


# ---- the command ----

AT_WORK = "An update of the models is being checked now. The server starts again by itself when that is done."


def by_hand(places: Places) -> int:
    """The same service that the timer starts, so that it goes on, or is put back, whatever happens to this window."""
    mark, state = places.state / "by-hand", places.state / "state.json"
    places.state.mkdir(mode=0o755, exist_ok=True)
    mark.touch()
    before = state.read_text() if state.exists() else ""
    print("Looking for newer AI models. If there is one, the server stops while it is checked, for about 7 minutes; it "
          "does not stop while a job runs. You can close this window: it goes on by itself.", flush=True)
    code, _ = call(["systemctl", "start", UNIT], 4 * 3600)   # longer than its TimeoutStartSec
    mark.unlink(missing_ok=True)
    after = state.read_text() if state.exists() else ""
    if after == before:
        print(f"It did not get to its end. See: journalctl -u {UNIT} -e", file=sys.stderr)
        return 1
    print(json.loads(after)["said"])
    return 0 if code == 0 else 1


def _stop_on_signals() -> None:
    """A signal ends the run the way an error does, so that what was begun is put back. Only the first one counts."""
    signals = (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)

    def stop(number, frame):
        for each in signals:
            signal.signal(each, signal.SIG_IGN)
        raise SystemExit(128 + number)

    for each in signals:
        signal.signal(each, stop)


def main(argv: Sequence[str] | None = None, update: Update | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ftccad-server update-models",
                                     description="Look for newer AI models now, as the Jetson does at 04:30.")
    what = parser.add_mutually_exclusive_group()
    what.add_argument("--check", action="store_true",
                      help="only say what happened last and what would be done; change nothing")
    what.add_argument("--nightly", action="store_true", help="for ftccad-models.service")
    what.add_argument("--recover", choices=("server", "all"),
                      help="for the services: put back a change that was cut off")
    args = parser.parse_args(argv)
    update = update or Update()
    places = update.places
    try:
        if args.check:
            return update.check()
        if args.recover == "server":   # just before the server starts
            if is_settled(places):   # looked at without the lock, so nothing may be changed here
                return 0
            with lock(places):
                if recover(places, start=False):
                    print("The last update was cut off before its checks had ended, so the old version is back.")
            return 0
        if args.recover == "all":      # after the nightly run, however it ended
            with lock(places):
                recover(places, start=True)
            if places.start.exists():   # no failure: an install, which asks this too, may be what helps
                print("The server did not start. See: journalctl -u ftccad-server -e", file=sys.stderr)
            return 0
        if not args.nightly:
            return by_hand(places)
        _stop_on_signals()
        with lock(places):
            mark = places.state / "by-hand"
            asked = mark.exists()
            mark.unlink(missing_ok=True)
            return update.run(by_hand=asked)
    except Locked:
        print(AT_WORK, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
