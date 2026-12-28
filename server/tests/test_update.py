"""The Jetson's own update of its models (update.py, switch.py), on stand-ins.

Real here: curl (with a folder in the place of the download server), the files, the links, the locks, and the
updater itself. Stand-ins: the AI programs, runuser, gpgv, systemctl (a "server" that is active or inactive, and that
asks the updater before it starts, as ftccad-server.service does), and doctor, which has tests of its own.
"""
import fcntl
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

import ftccad_server.models as models_module
from ftccad_server import ask_models, switch, update
from ftccad_server.models import load_models, newest_list
from ftccad_server.switch import Places, lock
from ftccad_server.update import Update

DEPLOY = Path(__file__).resolve().parents[2] / "deploy" / "jetson"
BOARD = (Path(__file__).parent / "fixtures" / "board" / "leaderboard.html").read_text()
TODAY = date(2026, 12, 28)
OLD, NEW = "2.1.358", "2.1.370"
CLAUDES = {"fable": "claude-fable-5-2", "opus": "claude-opus-5-6", "sonnet": "claude-sonnet-5-6", "haiku": "claude-haiku-5-5"}
GPTS = ["gpt-6.3-astra", "gpt-6.2-sol", "gpt-6.1-terra", "gpt-6-luna"]
LABELS = ["Claude Fable 5.2", "Claude Opus 5.6", "Claude Sonnet 5.6", "Claude Haiku 5.5",
          "GPT-6.3 Astra", "GPT-6.2 Sol", "GPT-6.1 Terra", "GPT-6 Luna"]

# The updater as a program of its own, with this test's places.
RUNNER = """import os, sys
from datetime import date
from pathlib import Path
import ftccad_server.models as models
from ftccad_server import switch, update
root = Path({root!r})
(root / "updater.pid").write_text(str(os.getpid())) if "--nightly" in sys.argv else None
models.UPDATED_FILE = root / "etc" / "models.json"
switch.STOP_S = 0.5
switch.BOOT_ID = root / "boot_id"
urls = [(root / "downloads" / name).as_uri() for name in ("claude", "board.html", "codex.json")]
places = switch.Places(root / "opt", root / "etc", root / "state", root / "homes")
sys.exit(update.main(sys.argv[1:], update.Update(places, *urls, today=lambda: date({today}))))
"""

STUBS = {
    # -u USER -- COMMAND...
    "runuser": 'echo "runuser $*" >> "$ROOT/calls"\nshift 3\nexec "$@"',
    "gpgv": 'sig=${@: -2:1}; file=${@: -1}\n'
            '[ "$(cat "$sig")" = "signed $("$PY" -c "import hashlib, sys; print(hashlib.sha256(open(sys.argv[1], \'rb\')'
            '.read()).hexdigest())" "$file")" ] || exit 1\n'
            'echo "[GNUPG:] GOODSIG BAA929FF1A7ECACE Anthropic"\n'
            'echo "[GNUPG:] VALIDSIG 31DDDE24DDFAB679F42D7BD2BAA929FF1A7ECACE 2026-12-24 0 0 4 0 1 10 00 '
            '31DDDE24DDFAB679F42D7BD2BAA929FF1A7ECACE"',
    "systemctl": """echo "systemctl $*" >> "$ROOT/calls"
case "$*" in
    "is-active ftccad-server.service") cat "$ROOT/server"; [ "$(cat "$ROOT/server")" = active ] ;;
    "kill --kill-who=main --signal=SIGUSR1 ftccad-server.service")
        if [ -e "$ROOT/job-runs" ]; then exit 0; fi
        echo inactive > "$ROOT/server" ;;
    "start ftccad-server.service")
        [ "$(cat "$ROOT/server")" = active ] && exit 0
        if [ -s "$ROOT/starts-that-fail" ]; then sed -i 1d "$ROOT/starts-that-fail"; exit 1; fi
        if [ -e "$ROOT/kill-at-start" ]; then rm "$ROOT/kill-at-start"; kill -9 "$(cat "$ROOT/updater.pid")"; exit 1; fi
        "$PY" "$ROOT/runner.py" --recover server || exit 1
        echo active > "$ROOT/server" ;;
    "start ftccad-models.service") "$PY" "$ROOT/runner.py" --nightly > "$ROOT/journal" 2>&1 ;;
    *) exit 99 ;;
esac""",
}

CLAUDE = """#!/bin/sh
echo "claude VERSION $* | $(env | sort | tr '\\n' ' ')| $(pwd)" >> "ROOT/calls"
while [ $# -gt 0 ]; do [ "$1" = --model ] && name=$2; shift; done
MODELS
printf '{"type":"system","subtype":"init","model":"%s"}\\n{"num_turns":TURNS,"result":"private","type":"result"}\\n' "$model"
"""

DOCTOR = """#!/bin/bash
list=$("$PY" -c 'import json, sys; print(",".join(m["label"] for m in json.load(open(sys.argv[1]))["models"]))' "$ROOT/etc/models.json")
echo "ftccad-server $* | $(readlink "$ROOT/opt/claude/current") | $(cat "$ROOT/server") | $list" >> "$ROOT/calls"
if [ -e "$ROOT/in-doctor" ]; then . "$ROOT/in-doctor"; fi
if [ -e "$ROOT/doctor-fails" ]; then
    echo "ok    Address: Fine."
    echo "FAIL  Claude Code lockdown: Not locked down: it used Bash."
    exit 1
fi
echo "All checks passed."
"""


class Jetson:
    def __init__(self, root: Path):
        self.root, self.opt, self.today = root, root / "opt", TODAY
        for folder in ("stubs", "opt/bin", "opt/empty/claude", "opt/empty/codex", "etc", "homes", "downloads/claude", "state"):
            (root / folder).mkdir(parents=True)
        for name, body in STUBS.items():
            self.program(root / "stubs" / name, f"#!/bin/bash\n{body}\n")
        self.program(self.opt / "bin" / "ftccad-server", DOCTOR)
        self.claude(OLD)
        (self.opt / "claude" / "current").symlink_to(OLD)
        self.gpts(*GPTS)
        (self.opt / "codex" / "current").symlink_to("0.177.1")
        self.file("server").write_text("active\n")
        self.publish(OLD)
        self.file("downloads/board.html").write_text(BOARD)
        self.codex_release("0.177.1")

    def file(self, name: str) -> Path:
        return self.root / name

    @staticmethod
    def program(path: Path, text: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        path.chmod(0o755)

    def claude_text(self, version, turns=0, **models) -> str:
        cases = "\n".join(f"[ \"$name\" = {name} ] && model='{model}'" for name, model in {**CLAUDES, **models}.items())
        return (CLAUDE.replace("VERSION", version).replace("ROOT", str(self.root)).replace("TURNS", str(turns))
                .replace("MODELS", cases))

    def claude(self, version, text=None) -> None:
        self.program(self.opt / "claude" / version / "claude", text or self.claude_text(version))

    def publish(self, version, text=None, signature=None, sent=None, **models) -> None:
        folder, text = self.file(f"downloads/claude/{version}"), text or self.claude_text(version, **models)
        (folder / "linux-arm64").mkdir(parents=True, exist_ok=True)
        (folder / "linux-arm64" / "claude").write_text(sent or text)
        manifest = json.dumps({"version": version, "platforms": {"linux-arm64": {
            "checksum": hashlib.sha256(text.encode()).hexdigest(), "size": len(text.encode())}}})
        (folder / "manifest.json").write_text(manifest)
        (folder / "manifest.json.sig").write_text(signature or f"signed {hashlib.sha256(manifest.encode()).hexdigest()}")
        self.file("downloads/claude/latest").write_text(f"{version}\n")

    def gpts(self, *slugs, **more) -> None:
        """The login's list, as `codex debug models` prints it. `more`: whole entries."""
        def entry(slug, **changes):
            return {"slug": slug, "visibility": "list", "upgrade": None, "supported_reasoning_levels": [
                {"effort": effort, "description": "x"} for effort in ("low", "medium", "high", "xhigh", "max")], **changes}

        models = [entry(slug) for slug in slugs] + [entry(slug.replace("_", "."), **changes) for slug, changes in more.items()]
        self.program(self.opt / "codex" / "0.177.1" / "codex",
                     f"#!/bin/sh\necho \"codex $*\" >> '{self.root}/calls'\ncat <<'END'\n{json.dumps({'models': models})}\nEND\n")

    def codex_release(self, version) -> None:
        self.file("downloads/codex.json").write_text(json.dumps({"url": "x", "tag_name": f"rust-v{version}"}))

    def in_the_place_of(self, old, new) -> None:
        """On BenchCAD's page."""
        self.file("downloads/board.html").write_text(BOARD.replace(old, new))

    # ---- running it ----

    def update(self, by_hand=False) -> int:
        urls = [self.file(f"downloads/{name}").as_uri() for name in ("claude", "board.html", "codex.json")]
        self.last = Update(Places(self.opt, self.root / "etc", self.root / "state", self.root / "homes"), *urls,
                           today=lambda: self.today)
        with lock(self.last.places):
            return self.last.run(by_hand)

    def command(self, *args) -> subprocess.CompletedProcess:
        """`python -m ftccad_server.update ARGS` in a process of its own."""
        self.write_runner()
        return subprocess.run([sys.executable, self.file("runner.py"), *args], capture_output=True, text=True, timeout=60)

    def write_runner(self) -> None:
        self.file("runner.py").write_text(RUNNER.format(root=str(self.root), today=f"{self.today:%Y, %-m, %-d}"))

    def boot(self) -> None:
        """The server starts, as after a power cut."""
        self.file("server").write_text("inactive\n")
        self.file("boot_id").write_text("another\n")
        self.write_runner()
        subprocess.run([self.file("stubs/systemctl"), "start", "ftccad-server.service"], check=True)

    # ---- what there is now ----

    @property
    def version(self) -> str:
        return os.readlink(self.opt / "claude" / "current")

    @property
    def versions(self) -> list[str]:
        return sorted(p.name for p in (self.opt / "claude").iterdir() if p.name != "current")

    @property
    def labels(self) -> list[str]:
        return [entry.label for entry in newest_list().models]

    @property
    def server(self) -> str:
        return self.file("server").read_text().strip()

    @property
    def said(self) -> str:
        return json.loads(self.file("state/state.json").read_text())["said"]

    def calls(self, start="") -> list[str]:
        calls = self.file("calls")
        return [line for line in calls.read_text().splitlines() if line.startswith(start)] if calls.exists() else []

    def as_before(self) -> bool:
        return (self.version, self.versions, self.labels) == (OLD, [OLD], LABELS) and self.nothing_is_left()

    def nothing_is_left(self) -> bool:
        """No note of a change, and none of what it keeps for the way back."""
        return not [path for name in ("switch.json", "start.json", "*.before") for path in self.root.rglob(name)]


@pytest.fixture
def jetson(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", f"{tmp_path / 'stubs'}:{os.environ['PATH']}")
    monkeypatch.setenv("ROOT", str(tmp_path))
    monkeypatch.setenv("PY", sys.executable)
    monkeypatch.setattr(models_module, "UPDATED_FILE", tmp_path / "etc" / "models.json")
    monkeypatch.setattr(switch, "STOP_S", 0.5)
    monkeypatch.setattr(switch, "BOOT_ID", tmp_path / "boot_id")
    (tmp_path / "boot_id").write_text("one\n")
    load_models.cache_clear()
    jetson = Jetson(tmp_path)
    jetson.write_runner()
    yield jetson
    load_models.cache_clear()


STOPPED = "systemctl kill"
OPUS = {"opus": "claude-opus-5-7"}


# ---- nothing new ----

def test_nothing_new_changes_nothing(jetson, capsys):
    assert jetson.update() == 0
    assert jetson.said == "Nothing new." and capsys.readouterr().out == "Nothing new.\n"
    assert jetson.as_before() and not jetson.file("etc/models.json").exists()
    assert not jetson.calls(STOPPED) and not jetson.calls("ftccad-server") and jetson.server == "active"


def test_a_new_claude_code_with_the_same_models_is_removed_again(jetson):
    jetson.publish(NEW)
    assert jetson.update() == 0
    assert jetson.said == f"Claude Code {NEW} has the same models, so the tested {OLD} stays."
    assert jetson.as_before() and not jetson.calls(STOPPED)
    asked = jetson.calls(f"claude {NEW}")
    jetson.today += timedelta(days=1)
    assert jetson.update() == 0 and jetson.said == "Nothing new."
    assert jetson.calls(f"claude {NEW}") == asked and len(asked) == 4   # not downloaded and asked a second time


def test_the_programs_are_asked_as_their_users_with_run_clis_environment_and_for_free(jetson, tmp_path):
    jetson.publish(NEW)
    jetson.update()
    [first, *_] = jetson.calls(f"claude {NEW}")
    assert "-p /usage --model haiku --output-format stream-json --verbose --restricted --tools  --strict-mcp-config " \
           "--no-session-persistence |" in first
    names = {word.split("=")[0] for word in first.split("|")[1].split()} - {"PWD", "OLDPWD", "SHLVL", "_"}
    run_cli = (DEPLOY / "run-cli").read_text()
    line = run_cli[run_cli.index("exec env -i"):]
    assert names == set(re.findall(r"\b([A-Z_]+)=", line)) == {
        "HOME", "USER", "LOGNAME", "PATH", "LANG", "LC_ALL", "DISABLE_AUTOUPDATER"}
    assert f'SAFE_PATH={ask_models.SAFE_PATH}\n' in run_cli
    assert f"HOME={tmp_path}/homes/ftccad-claude " in first and first.endswith("| " + str(tmp_path / "opt/empty/claude"))
    assert all(call.startswith("runuser -u ftccad-claude -- env -i ") for call in jetson.calls("runuser") if "/usage" in call)
    assert [call for call in jetson.calls("runuser") if "debug models" in call][0].startswith("runuser -u ftccad-codex -- env -i ")


# ---- a new Claude model ----

def test_a_new_model_takes_the_old_ones_place_after_the_checks(jetson):
    jetson.publish(NEW, **OPUS)
    assert jetson.update() == 0
    assert jetson.said.startswith(f"Claude Opus 5.7 replaced Claude Opus 5.6 and Claude Code {NEW} replaced {OLD}. "
                                  "The server was down for a few seconds.")
    assert jetson.version == NEW and jetson.versions == [OLD, NEW] and jetson.server == "active"
    assert jetson.nothing_is_left()
    assert jetson.labels == ["Claude Opus 5.7" if label == "Claude Opus 5.6" else label for label in LABELS]
    # Checked once, on the new program and list, with the server stopped: the lockdown, and the new model itself.
    [check] = jetson.calls("ftccad-server")
    assert check.split(" | ")[:3] == ["ftccad-server doctor --live --only claude --try opus", NEW, "inactive"]
    assert "Claude Opus 5.7" in check and any(c.startswith("runuser -u ftccad -- ") for c in jetson.calls("runuser"))
    # The old model's score is not the new one's.
    opus = next(model for model in load_models() if model.id == "opus")
    assert opus.is_new and set(opus.ranks.values()) == {None}
    assert opus.scores_from["read_on"] == "2026-12-28"
    jetson.today += timedelta(days=1)
    before = jetson.calls("ftccad-server")
    assert jetson.update() == 0 and jetson.calls("ftccad-server") == before and jetson.said == "Nothing new."


def test_a_new_model_has_the_boards_score_for_exactly_its_label(jetson):
    jetson.publish(NEW, **OPUS)
    jetson.in_the_place_of("Claude Opus 5.5 (", "Claude Opus 5.7 (")
    jetson.update()
    opus = next(entry for entry in newest_list().models if entry.id == "opus")
    assert (opus.scores["high"].score, opus.scores["max"].score, opus.is_new) == (0.297, 0.653, False)


def test_two_new_models_are_one_change_and_the_version_before_the_last_is_removed(jetson):
    jetson.publish("2.1.365", **OPUS)
    jetson.update()
    jetson.today += timedelta(days=1)
    jetson.publish(NEW, **OPUS, haiku="claude-haiku-6", fable="claude-fable-5-3-20270101")
    assert jetson.update() == 0
    assert jetson.said.startswith("Claude Fable 5.3 replaced Claude Fable 5.2, Claude Haiku 6 replaced Claude Haiku 5.5 and "
                                  f"Claude Code {NEW} replaced 2.1.365.") or jetson.said.startswith(
        "Claude Haiku 6 replaced Claude Haiku 5.5, Claude Fable 5.3 replaced Claude Fable 5.2 and "
        f"Claude Code {NEW} replaced 2.1.365.")
    assert jetson.versions == ["2.1.365", NEW] and len(jetson.calls("ftccad-server")) == 2


@pytest.mark.parametrize("changes, said", [
    ({"signature": "signed by nobody"}, f"The manifest of Claude Code {NEW} is not signed with Anthropic's key, so it was not used."),
    ({"sent": "#!/bin/sh\necho evil\n"},
     f"Claude Code {NEW} is not the file that its manifest names (SHA-256), so it was not used."),
])
def test_a_release_that_is_not_genuine_is_never_run(jetson, changes, said):
    jetson.publish(NEW, **OPUS, **changes)
    assert jetson.update() == 1
    assert jetson.said == said and jetson.as_before()
    assert not jetson.calls(f"claude {NEW}") and not jetson.calls(STOPPED) and not jetson.calls("ftccad-server")


@pytest.mark.parametrize("own_list", [False, True])
def test_failed_checks_put_everything_back(jetson, own_list):
    if own_list:   # the Jetson has written a list before: it comes back as it was, to the letter
        jetson.file("etc/models.json").write_text(newest_list().text() + "\n")
    before = jetson.file("etc/models.json").read_text() if own_list else None
    jetson.publish(NEW, **OPUS)
    jetson.file("in-doctor").write_text('cp "$ROOT/etc/models.json" "$ROOT/seen"; touch "$ROOT/doctor-fails"\n')
    jetson.file("downloads/board.html").unlink()   # so that nothing else writes the list
    assert jetson.update() == 1
    assert "Claude Opus 5.7 did not pass the checks, so the version before stays: Claude Code lockdown: Not locked " \
           "down: it used Bash. Next try on 2026-12-29." in jetson.said
    assert jetson.as_before() and jetson.server == "active"
    assert "Opus 5.7" in jetson.file("seen").read_text()   # it was checked with the new list in place
    assert (jetson.file("etc/models.json").read_text() if own_list else None) == before
    assert own_list or not jetson.file("etc/models.json").exists()


def test_what_keeps_failing_is_tried_less_and_less_often_but_by_hand_at_once(jetson):
    jetson.publish(NEW, **OPUS)
    jetson.file("doctor-fails").touch()
    tried = []
    for day in range(20):
        jetson.today, count = TODAY + timedelta(days=day), len(jetson.calls("ftccad-server"))
        jetson.update()
        if len(jetson.calls("ftccad-server")) > count:
            tried.append(day)
        else:
            assert "What failed its checks before is tried again on" in jetson.said and jetson.as_before()
    assert tried == [0, 1, 3, 7, 14]
    jetson.file("doctor-fails").unlink()
    assert jetson.update(by_hand=True) == 0 and jetson.version == NEW
    assert "failed" not in jetson.last.state or not jetson.last.state["failed"]


def test_a_disk_without_enough_room_is_one_line_and_the_next_night_tries_again(jetson, monkeypatch):
    jetson.publish(NEW, **OPUS)
    real = shutil.disk_usage
    monkeypatch.setattr(shutil, "disk_usage", lambda path: real(path)._replace(free=4_900_000_000))
    assert jetson.update() == 0
    assert jetson.said.startswith(f"Claude Code {NEW} needs ") and jetson.said.endswith(
        " and 5 GB of the disk must stay free, so it was not downloaded.")
    assert jetson.as_before() and not jetson.calls(f"claude {NEW}") and not jetson.calls(STOPPED)
    monkeypatch.setattr(shutil, "disk_usage", real)
    jetson.today += timedelta(days=1)
    assert jetson.update() == 0 and jetson.version == NEW


# ---- the server: never stopped under a job, and as it was before ----

def test_while_a_job_runs_nothing_changes_and_the_next_night_goes_on(jetson):
    jetson.publish(NEW, **OPUS)
    jetson.file("job-runs").touch()
    assert jetson.update() == 0
    assert "The server was at work, so Claude Opus 5.7 waits for the next night." in jetson.said
    assert (jetson.version, jetson.labels, jetson.server) == (OLD, LABELS, "active") and not jetson.calls("ftccad-server")
    assert not jetson.file("state/switch.json").exists()
    jetson.file("job-runs").unlink()
    jetson.file(f"downloads/claude/{NEW}/linux-arm64/claude").unlink()   # it was kept: not downloaded again
    jetson.today += timedelta(days=1)
    assert jetson.update() == 0 and jetson.version == NEW


@pytest.mark.parametrize("state", ["activating", ""])
def test_a_server_that_is_not_surely_stopped_counts_as_running(jetson, state):
    """While it starts, or if systemctl does not answer: then nothing is changed under it."""
    jetson.publish(NEW, **OPUS)
    jetson.file("job-runs").touch()   # it does not stop
    jetson.file("server").write_text(f"{state}\n")
    assert jetson.update() == 0
    assert "waits for the next night" in jetson.said and jetson.version == OLD and not jetson.calls("ftccad-server")


def test_a_program_that_waited_goes_when_there_is_a_newer_one(jetson):
    jetson.publish("2.1.365", **OPUS)
    jetson.file("job-runs").touch()
    jetson.update()
    assert jetson.versions == [OLD, "2.1.365"]
    jetson.publish(NEW, **OPUS)
    jetson.update()
    assert jetson.versions == [OLD, NEW]


@pytest.mark.parametrize("fails", [False, True])
def test_a_server_that_was_stopped_stays_stopped(jetson, fails):
    jetson.publish(NEW, **OPUS)
    jetson.file("server").write_text("inactive\n")
    if fails:
        jetson.file("doctor-fails").touch()
    assert jetson.update() == int(fails)
    assert jetson.server == "inactive" and not jetson.calls(STOPPED) and not jetson.calls("systemctl start")
    assert jetson.version == (OLD if fails else NEW) and "The server was down" not in jetson.said


def test_the_server_can_not_be_started_on_a_program_that_is_being_checked(jetson):
    jetson.publish(NEW, **OPUS)
    jetson.file("in-doctor").write_text('"$ROOT/stubs/systemctl" start ftccad-server.service 2> "$ROOT/refused"\n')
    assert jetson.update() == 0
    assert jetson.file("refused").read_text() == update.AT_WORK + "\n"
    [check] = jetson.calls("ftccad-server")
    assert check.split(" | ")[2] == "inactive" and jetson.server == "active" and jetson.version == NEW


# ---- cut off in the middle ----

def test_after_a_power_cut_during_the_checks_the_server_starts_on_the_old_version(jetson):
    jetson.publish(NEW, **OPUS)
    jetson.file("in-doctor").write_text('kill -9 "$(cat "$ROOT/updater.pid")"; sleep 0.2\n')
    assert jetson.command("--nightly").returncode == -signal.SIGKILL
    assert jetson.version == NEW and "Claude Opus 5.7" in jetson.labels   # as the power cut left it
    jetson.boot()
    assert (jetson.version, jetson.labels, jetson.server) == (OLD, LABELS, "active")
    assert not jetson.file("state/switch.json").exists()
    # It counts as a failed try, so it is not repeated every night.
    jetson.file("in-doctor").unlink()
    checks = len(jetson.calls("ftccad-server"))
    assert jetson.update() == 0
    assert jetson.said == ("The last try of Claude Opus 5.7 was cut off before the checks had ended, so the version before "
                           "is back. What failed its checks before is tried again on 2026-12-29.")
    assert len(jetson.calls("ftccad-server")) == checks
    jetson.today += timedelta(days=1)
    assert jetson.update() == 0 and jetson.version == NEW


def test_after_a_cut_off_try_by_hand_goes_on_at_once_and_ends_well(jetson):
    jetson.publish(NEW, **OPUS)
    jetson.file("in-doctor").write_text('kill -9 "$(cat "$ROOT/updater.pid")"; sleep 0.2\n')
    jetson.command("--nightly")
    jetson.file("in-doctor").unlink()
    assert jetson.update(by_hand=True) == 0
    assert jetson.version == NEW and "Next try" not in jetson.said and "Claude Opus 5.7 replaced Claude Opus 5.6" in jetson.said


def test_a_run_that_was_killed_is_put_back_by_its_service_and_the_server_started(jetson):
    jetson.publish(NEW, **OPUS)
    jetson.file("in-doctor").write_text('kill -9 "$(cat "$ROOT/updater.pid")"; sleep 0.2\n')
    jetson.command("--nightly")
    assert jetson.server == "inactive"
    assert jetson.command("--recover", "all").returncode == 0   # ExecStopPost of ftccad-models.service
    assert (jetson.version, jetson.labels, jetson.server) == (OLD, LABELS, "active")


def test_a_run_that_is_told_to_stop_puts_everything_back_itself(jetson):
    jetson.publish(NEW, **OPUS)
    jetson.file("in-doctor").write_text('kill -TERM "$(cat "$ROOT/updater.pid")"; sleep 5\n')
    assert jetson.command("--nightly").returncode == 128 + signal.SIGTERM
    assert (jetson.version, jetson.labels, jetson.server) == (OLD, LABELS, "active")
    assert not jetson.file("state/switch.json").exists()


def test_a_crash_after_the_checks_does_not_leave_the_server_stopped(jetson):
    jetson.publish(NEW, **OPUS)
    jetson.file("kill-at-start").touch()
    assert jetson.command("--nightly").returncode == -signal.SIGKILL
    assert jetson.server == "inactive"
    assert jetson.command("--recover", "all").returncode == 0
    assert (jetson.version, jetson.server) == (NEW, "active") and "Claude Opus 5.7" in jetson.labels   # it had passed
    jetson.file("downloads/board.html").unlink()
    assert jetson.update() == 0
    assert f"Claude Opus 5.7 replaced Claude Opus 5.6 and Claude Code {NEW} replaced {OLD}." in jetson.said


def test_a_server_that_starts_with_nothing_to_put_back_just_starts(jetson):
    assert jetson.command("--recover", "server").returncode == 0
    jetson.file("state/start.json").write_text(json.dumps({"running": True}))   # settled: only the start was missing
    result = jetson.command("--recover", "server")
    assert (result.returncode, result.stdout) == (0, "") and jetson.version == OLD
    assert jetson.file("state/start.json").exists()   # until the server runs: this start can still fail
    jetson.file("server").write_text("active\n")
    assert jetson.command("--recover", "all").returncode == 0 and jetson.nothing_is_left()


def test_a_start_never_removes_the_note_of_a_change_that_begins_just_then(jetson, monkeypatch):
    """A start looks without the lock. What it saw as settled can be a change with a way back a moment later."""
    real = update.is_settled

    def settled_and_then_a_change_begins(places):
        settled = real(places)
        places.note.write_text("{}")
        return settled
    monkeypatch.setattr(update, "is_settled", settled_and_then_a_change_begins)
    places = Places(jetson.opt, jetson.file("etc"), jetson.file("state"), jetson.file("homes"))
    assert update.main(["--recover", "server"], Update(places)) == 0 and places.note.exists()


# From here on no new file or link can be made where the way back needs one, as on a full disk.
FULL = """ln -sf /dev/full "$ROOT/etc/models.json.new"; ln -sf /dev/full "$ROOT/state/switch.json.new"
ln -sf /dev/full "$ROOT/state/start.json.new"; mkdir "$ROOT/opt/claude/current.new"
"""


@pytest.mark.parametrize("own_list", [False, True])
@pytest.mark.parametrize("passes", [True, False])
def test_a_disk_that_fills_up_during_the_checks_does_not_leave_the_server_stopped(jetson, passes, own_list):
    if own_list:
        jetson.file("etc/models.json").write_text(newest_list().text() + "\n")
    before = jetson.file("etc/models.json").read_text() if own_list else None
    jetson.publish(NEW, **OPUS)
    jetson.file("in-doctor").write_text(FULL + ("" if passes else 'touch "$ROOT/doctor-fails"\n'))
    night = jetson.command("--nightly")
    assert jetson.server == "active" and jetson.nothing_is_left()
    assert "Traceback" not in night.stderr and ("No space left on device." in jetson.said) is not passes
    assert jetson.version == (NEW if passes else OLD) and ("Claude Opus 5.7" in jetson.labels) is passes
    if not passes:
        models = jetson.file("etc/models.json")
        assert (models.read_text() if models.exists() else None) == before


def test_a_disk_that_is_full_to_the_end_is_said_in_one_line(jetson):
    jetson.publish(NEW, **OPUS)
    jetson.file("in-doctor").write_text(FULL + 'ln -sf /dev/full "$ROOT/state/state.json.new"\n')
    night = jetson.command("--nightly")
    assert night.returncode == 1 and jetson.server == "active" and jetson.version == NEW
    assert "No space left on device." in night.stdout and "Traceback" not in night.stderr


def test_a_disk_that_is_full_before_never_stops_the_server(jetson):
    jetson.publish(NEW, **OPUS)
    jetson.file("state/switch.json.new").symlink_to("/dev/full")
    assert jetson.command("--nightly").returncode == 1
    assert jetson.server == "active" and jetson.version == OLD and not jetson.calls(STOPPED)


def test_a_server_start_that_fails_is_tried_again_until_the_server_runs(jetson):
    jetson.publish(NEW, **OPUS)
    jetson.file("starts-that-fail").write_text("1\n2\n")
    assert jetson.command("--nightly").returncode == 1
    assert jetson.said.endswith("The server did not start again. That is tried once more now, and every night. See: "
                                "journalctl -u ftccad-server -e.")
    assert jetson.version == NEW and "Claude Opus 5.7 replaced Claude Opus 5.6" in jetson.said   # it had passed
    result = jetson.command("--recover", "all")   # ExecStopPost; install.sh asks the same, and goes on
    assert (result.returncode, jetson.server) == (0, "inactive") and "did not start" in result.stderr
    jetson.today += timedelta(days=1)
    assert jetson.update() == 0 and jetson.server == "active" and jetson.nothing_is_left()


def test_a_start_that_is_owed_is_not_forgotten_by_the_next_change(jetson):
    jetson.publish(NEW, **OPUS)
    jetson.file("server").write_text("inactive\n")
    jetson.file("state/start.json").write_text(json.dumps({"running": True}))
    jetson.file("starts-that-fail").write_text("1\n")
    assert jetson.update() == 0 and jetson.version == NEW and jetson.server == "active"


def test_after_a_power_cut_a_server_that_was_stopped_by_hand_since_stays_stopped(jetson):
    """The computer's own start has started the server, so nothing is owed any more."""
    jetson.publish(NEW, **OPUS)
    jetson.file("in-doctor").write_text('kill -9 "$(cat "$ROOT/updater.pid")"; sleep 0.2\n')
    jetson.command("--nightly")
    jetson.boot()
    assert jetson.server == "active"
    jetson.file("server").write_text("inactive\n")
    jetson.file("in-doctor").unlink()
    assert jetson.update() == 0 and jetson.server == "inactive" and jetson.nothing_is_left()


def test_only_root_can_open_the_lock(jetson):
    """Whoever can open it, if only to read, can hold it: that stopped updates, installs and a start of the server."""
    lock_file = jetson.file("state/lock")
    for made_before in (False, True):
        if made_before:
            lock_file.chmod(0o644)
        assert jetson.command("--nightly").returncode == 0
        assert lock_file.stat().st_mode & 0o777 == 0o600


def test_two_updates_do_not_run_at_once(jetson):
    with open(jetson.file("state/lock"), "w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        result = jetson.command("--nightly")
    assert (result.returncode, result.stderr) == (1, update.AT_WORK + "\n") and not jetson.calls("claude")


# ---- Claude Code that answers in other ways ----

def test_a_program_that_no_longer_answers_is_replaced_also_by_one_with_the_same_models(jetson):
    jetson.claude(OLD, "#!/bin/sh\nexit 1\n")
    jetson.publish(NEW)
    assert jetson.update() == 0
    assert jetson.said.startswith(f"Claude Code {NEW} replaced {OLD}, which no longer answered.")
    assert jetson.version == NEW and jetson.labels == LABELS
    [check] = jetson.calls("ftccad-server")
    assert check.startswith("ftccad-server doctor --live --only claude | ")


def test_without_a_newer_one_it_says_that_the_program_does_not_answer(jetson):
    jetson.claude(OLD, "#!/bin/sh\nexit 1\n")
    assert jetson.update() == 0
    assert jetson.said == f"Claude Code {OLD} does not say which model `haiku` means, and there is no newer one."


@pytest.mark.parametrize("changes, why", [
    ({"turns": 1}, "it used the plan to say which models it has"),
    ({"opus": "claude-fable-6"}, "it runs Claude Fable 6 for `opus`"),
    ({"opus": "claude-next"}, "it runs a model with an unknown name for `opus`"),
    ({"text": "#!/bin/sh\necho '[]'\n"}, "it does not say which model `haiku` means"),
])
def test_a_version_with_an_odd_answer_is_not_used(jetson, changes, why):
    turns = changes.pop("turns", None)
    jetson.publish(NEW, **({"text": jetson.claude_text(NEW, turns=turns)} if turns else changes))
    assert jetson.update() == 1
    assert f"Claude Code {NEW} did not pass the checks, so the version before stays: {why}. Next try on 2026-12-29." in jetson.said
    assert jetson.as_before() and not jetson.calls(STOPPED)
    if turns:   # what costs something is asked once, on the smallest model, and not again
        [asked] = jetson.calls(f"claude {NEW}")
        assert "--model haiku" in asked


def test_a_version_that_would_go_back_is_not_used(jetson):
    jetson.publish(NEW, opus="claude-opus-5-5", fable="claude-fable-6")
    assert jetson.update() == 0
    assert jetson.said == f"Claude Code {NEW} would go back to Claude Opus 5.5, so {OLD} stays." and jetson.as_before()


def test_a_label_that_is_ahead_of_the_program_is_made_true(jetson):
    """The list says Opus 5.6, but the installed program is one that still runs 5.5."""
    jetson.claude(OLD, jetson.claude_text(OLD, opus="claude-opus-5-5"))
    assert jetson.update() == 0
    assert jetson.said == f"Claude Code {OLD} still runs Claude Opus 5.5, not Claude Opus 5.6 as the list says. Run install.sh again."
    jetson.publish(NEW)
    assert jetson.update() == 0
    assert jetson.said.startswith(f"Claude Opus 5.6 replaced Claude Opus 5.5 and Claude Code {NEW} replaced {OLD}.")
    opus = next(entry for entry in newest_list().models if entry.id == "opus")
    assert opus.scores["max"].score == 0.914 and not opus.is_new


def test_a_name_that_means_a_newer_model_without_a_new_program_gets_its_label(jetson):
    jetson.claude(OLD, jetson.claude_text(OLD, **OPUS))
    assert jetson.update() == 0
    assert jetson.said.startswith("Claude Opus 5.7 replaced Claude Opus 5.6. The server was down")
    [check] = jetson.calls("ftccad-server")
    assert check.startswith("ftccad-server doctor --only claude --try opus | ") and jetson.version == OLD


def test_a_name_that_means_a_newer_model_and_keeps_failing_is_tried_less_and_less_often(jetson):
    jetson.claude(OLD, jetson.claude_text(OLD, **OPUS))
    jetson.file("doctor-fails").touch()
    tried = []
    for day in range(20):
        jetson.today, count = TODAY + timedelta(days=day), len(jetson.calls(STOPPED))
        jetson.update()
        if len(jetson.calls(STOPPED)) > count:
            tried.append(day)
    assert tried == [0, 1, 3, 7, 14] and jetson.server == "active" and jetson.labels == LABELS


def test_a_name_that_means_a_newer_model_that_fails_is_not_told_as_the_old_one(jetson):
    """The program decides what `opus` means, so the version before does not come back."""
    jetson.claude(OLD, jetson.claude_text(OLD, **OPUS))
    jetson.file("doctor-fails").touch()
    assert jetson.update() == 1
    assert "Claude Opus 5.7 did not pass the checks" in jetson.said and "stays" not in jetson.said
    assert f"Claude Code {OLD} runs it already in the place of Claude Opus 5.6" in jetson.said


def test_while_that_waits_a_newer_program_is_looked_at_and_may_pass(jetson):
    jetson.claude(OLD, jetson.claude_text(OLD, **OPUS))
    jetson.publish(NEW, **OPUS)
    jetson.file("in-doctor").write_text(
        f'if [ "$(readlink "$ROOT/opt/claude/current")" = {OLD} ]; then touch "$ROOT/doctor-fails"; '
        'else rm -f "$ROOT/doctor-fails"; fi\n')
    for day in range(3):
        jetson.today = TODAY + timedelta(days=day)
        jetson.update()
    assert jetson.version == NEW and "Claude Opus 5.7" in jetson.labels
    assert f"Claude Opus 5.7 replaced Claude Opus 5.6 and Claude Code {NEW} replaced {OLD}." in jetson.said


# ---- Codex ----

def test_a_newer_gpt_takes_the_place_of_its_line_after_one_request(jetson):
    jetson.gpts("gpt-6.4-sol", *GPTS, "gpt-6.3-sol")
    assert jetson.update() == 0
    assert jetson.said.startswith("GPT-6.4 Sol replaced GPT-6.2 Sol. The server was down for")
    assert jetson.labels == [label.replace("GPT-6.2 Sol", "GPT-6.4 Sol") for label in LABELS]
    sol = next(entry for entry in newest_list().models if entry.id == "gpt-6.4-sol")
    assert sol.is_new and not sol.scores and jetson.server == "active"
    [check] = jetson.calls("ftccad-server")
    assert check.startswith(f"ftccad-server doctor --only codex --try gpt-6.4-sol | {OLD} | inactive | ")


@pytest.mark.parametrize("model, said", [
    ({"gpt-6_4-sol": {"visibility": "hide"}}, "Nothing new."),
    ({"gpt-6_4-sol": {"supported_reasoning_levels": [{"effort": "medium"}, {"effort": "high"}]}}, "Nothing new."),
    ({"gpt-7-nova": {}}, "Nothing new."),                                         # another line is no replacement
    ({"gpt-6_2-sol-fast": {}}, "Nothing new."),
    ({"gpt-5_6-terra": {"upgrade": {"model": "gpt-6-sol"}}}, "Nothing new."),     # as in the real list
    ({"gpt-5_6-sol": {"upgrade": {"model": "gpt-6.4-sol"}}}, "A newer Codex is needed for GPT-6.4 Sol."),
])
def test_a_gpt_that_can_not_be_used_is_not_put_in_the_list(jetson, model, said):
    jetson.gpts(*GPTS, **model)
    assert jetson.update() == 0
    assert jetson.said == said and jetson.as_before() and not jetson.calls(STOPPED)


def test_of_two_new_gpts_the_one_that_works_counts(jetson):
    jetson.gpts(*GPTS, "gpt-6.4-astra", "gpt-6.4-sol")
    jetson.file("in-doctor").write_text('rm -f "$ROOT/doctor-fails"; [[ "$*" != *astra* ]] || touch "$ROOT/doctor-fails"\n')
    assert jetson.update() == 1
    assert "GPT-6.4 Astra did not pass the checks" in jetson.said and "GPT-6.4 Sol replaced GPT-6.2 Sol." in jetson.said
    assert "GPT-6.3 Astra" in jetson.labels and "GPT-6.4 Sol" in jetson.labels
    jetson.today += timedelta(days=1)
    jetson.file("in-doctor").unlink()
    jetson.file("doctor-fails").unlink(missing_ok=True)
    assert jetson.update() == 0 and "GPT-6.4 Astra" in jetson.labels


def test_a_gpt_that_left_the_logins_list_and_a_list_that_cant_be_read_are_said(jetson):
    jetson.gpts(*GPTS[1:])
    assert jetson.update() == 0
    assert jetson.said == "GPT-6.3 Astra is no longer in the list of the ChatGPT login." and jetson.labels == LABELS
    jetson.program(jetson.opt / "codex" / "0.177.1" / "codex", "#!/bin/sh\necho 'Not logged in as someone@example.com'\n")
    assert jetson.update() == 0
    assert jetson.said == "Codex's list of models could not be read."


def test_a_newer_codex_is_only_told_of(jetson):
    jetson.codex_release("0.180.0")
    assert jetson.update() == 0
    assert jetson.said == ("Codex 0.180.0 is out and this server has 0.177.1: newer GPT models may need it. "
                           "It is updated by hand (deploy/jetson/versions.env).")
    assert jetson.as_before()


# ---- the scores ----

def scores(id="opus"):
    return next(entry for entry in newest_list().models if entry.id == id).scores


def test_the_scores_are_read_again_after_7_days_without_stopping_the_server(jetson):
    jetson.in_the_place_of(">0.914<", ">0.950<")
    jetson.today = date(2027, 1, 2)
    assert jetson.update() == 0 and jetson.said == "Nothing new." and scores()["max"].score == 0.914
    jetson.today = date(2027, 1, 3)
    assert jetson.update() == 0 and jetson.said == "New scores from BenchCAD."
    assert scores()["max"].score == 0.95 and newest_list().scores_from.read_on == jetson.today
    assert not jetson.calls(STOPPED) and not jetson.calls("ftccad-server")


def test_a_board_that_cant_be_read_keeps_the_old_scores_and_their_date(jetson):
    good = newest_list()
    jetson.today = date(2027, 1, 3)
    for page, why in ((BOARD[:9000], "the page has no table with a Harness column"),
                      ("", "the page has no table with a Harness column"),
                      (None, "the page of BenchCAD could not be downloaded (curl: 37)")):
        jetson.file("downloads/board.html").unlink(missing_ok=True)
        if page is not None:
            jetson.file("downloads/board.html").write_text(page)
        assert jetson.update() == 0
        assert jetson.said == f"The scores are still those of 2026-12-27: {why}."
        assert newest_list() == good and not jetson.file("etc/models.json").exists()
        jetson.today += timedelta(days=1)   # it is tried every night until it works


def test_a_new_model_without_the_board_is_new_and_not_scored(jetson):
    jetson.publish(NEW, **OPUS)
    jetson.file("downloads/board.html").write_text("<html>")
    assert jetson.update() == 0
    assert "Claude Opus 5.7 replaced Claude Opus 5.6" in jetson.said and "The scores are still those of 2026-12-27" in jetson.said
    assert scores() == {} and scores("fable")["max"].score == 0.835
    assert newest_list().scores_from.read_on == date(2026, 12, 27)
    jetson.in_the_place_of("Claude Opus 5.5 (", "Claude Opus 5.7 (")
    jetson.today += timedelta(days=1)
    assert jetson.update() == 0 and scores()["max"].score == 0.653   # not a week later


# ---- the switch in ftccad.env ----

@pytest.mark.parametrize("line, runs", [
    ("", True), ("FTCCAD_AUTO_UPDATE=1\n", True), ("FTCCAD_AUTO_UPDATE=\n", True), ("# FTCCAD_AUTO_UPDATE=0\n", True),
    ("FTCCAD_AUTO_UPDATE=0\n", False), ('FTCCAD_AUTO_UPDATE="0" # not now\n', False), ("FTCCAD_AUTO_UPDATE=off\n", False)])
def test_updates_can_be_switched_off_and_a_missing_setting_means_on(jetson, line, runs):
    jetson.file("etc/ftccad.env").write_text(f"FTCCAD_MAX_JOBS=2\n{line}")
    jetson.publish(NEW, **OPUS)
    assert jetson.update() == 0
    assert jetson.version == (NEW if runs else OLD)
    if not runs:
        assert "FTCCAD_AUTO_UPDATE" in jetson.said and not jetson.calls("claude")
        assert jetson.update(by_hand=True) == 0 and jetson.version == NEW


def test_a_new_ftccad_env_has_the_switch_on():
    assert "\nFTCCAD_AUTO_UPDATE=1\n" in (DEPLOY / "ftccad.env").read_text()


# ---- the command ----

def test_by_hand_it_runs_as_the_service_and_says_what_happened(jetson):
    jetson.publish(NEW, **OPUS)
    jetson.file("etc/ftccad.env").write_text("FTCCAD_AUTO_UPDATE=0\n")   # by hand it runs all the same
    result = jetson.command()
    assert result.returncode == 0, result.stderr
    first, *last = result.stdout.splitlines()
    assert "about 7 minutes" in first and "does not stop while a job runs" in first and "close this window" in first
    assert len(last) == 1 and last[0].startswith("Claude Opus 5.7 replaced Claude Opus 5.6 ")
    assert jetson.calls("systemctl start ftccad-models.service") and not jetson.file("state/by-hand").exists()
    assert "All checks passed." in jetson.file("journal").read_text()   # doctor's own lines are in the log


def test_by_hand_a_run_that_breaks_says_where_to_look(jetson):
    jetson.program(jetson.file("stubs/systemctl"), "#!/bin/sh\nexit 1\n")
    result = jetson.command()
    assert result.returncode == 1 and "journalctl -u ftccad-models.service -e" in result.stderr


def snapshot(jetson) -> dict:
    return {str(p.relative_to(jetson.root)): os.readlink(p) if p.is_symlink() else p.read_bytes()
            for p in jetson.root.rglob("*") if (p.is_symlink() or p.is_file()) and p.name != "calls"}


def test_check_says_what_would_happen_and_changes_nothing(jetson):
    before = snapshot(jetson)
    result = jetson.command("--check")
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == [
        "Models now: " + ", ".join(LABELS[:-1]) + " and GPT-6 Luna.",
        "Scores: BenchCAD, read on 2026-12-27.",
        f"Programs: Claude Code {OLD}, Codex 0.177.1.",
        "It has not run yet.",
        "",
        "The next run (every night at 04:30, or now: sudo ftccad-server update-models):",
        f"  Claude: nothing to do, {OLD} is the newest Claude Code.",
        "  GPT: nothing new in the list of the ChatGPT login.",
        "  Scores: reads them again on 2027-01-03."]
    assert snapshot(jetson) == before


def test_check_tells_of_what_is_new_and_of_what_happened(jetson):
    jetson.publish("2.1.365", **OPUS)
    jetson.update()
    jetson.publish(NEW)
    jetson.gpts(*GPTS, "gpt-6.4-sol")
    jetson.codex_release("0.180.0")
    jetson.file("etc/ftccad.env").write_text("FTCCAD_AUTO_UPDATE=0\n")
    before = snapshot(jetson)
    lines = jetson.command("--check").stdout.splitlines()
    assert snapshot(jetson) == before and not jetson.calls(f"claude {NEW}")
    assert lines[3].startswith("Last run, ") and "Claude Opus 5.7 replaced Claude Opus 5.6" in lines[3]
    assert lines[5] == "Last changes:" and lines[6].endswith(lines[3].split(": ", 1)[1])
    assert lines[9:] == [
        "  Updates of the models are switched off (FTCCAD_AUTO_UPDATE=0 in /etc/ftccad/ftccad.env). By hand it still runs, and then:",
        f"  Claude: downloads Claude Code {NEW} (about 350 MB), checks that it is Anthropic's, and asks it for its models. "
        "Only if one is newer does it replace 2.1.365, after doctor has passed on it.",
        "  GPT: tries GPT-6.4 Sol in the place of GPT-6.2 Sol.",
        "  Codex 0.180.0 is out and this server has 0.177.1: newer GPT models may need it. It is updated by hand "
        "(deploy/jetson/versions.env).",
        "  Scores: reads them again on 2027-01-04."]


def test_nothing_that_a_program_prints_is_ever_shown(jetson, capsys):
    jetson.claude(OLD, "#!/bin/sh\necho 'someone@example.com'; echo '{\"type\":\"system\",\"subtype\":\"init\",\"model\":\"<b>x\"}'\n"
                       "echo '{\"type\":\"result\",\"num_turns\":0}'\n")
    jetson.program(jetson.opt / "codex" / "0.177.1" / "codex", "#!/bin/sh\necho 'someone@example.com'\n")
    jetson.update()
    assert "example.com" not in capsys.readouterr().out + jetson.said and "<b>" not in jetson.said
