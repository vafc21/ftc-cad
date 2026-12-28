"""The files of deploy/jetson. What only the Jetson can show (the users, sudo, systemd, the real
programs) is in deploy/jetson/README.md; here: that they agree with the server and with each other,
and that `install.sh --plan` changes nothing."""
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tomllib
from pathlib import Path

import pytest

from ftccad_server import launch
from ftccad_server.config import Settings
from ftccad_server.doctor import MIN_VERSIONS

DEPLOY = Path(__file__).resolve().parents[2] / "deploy" / "jetson"
SCRIPTS = ["install.sh", "run-cli", "stop-cli", "ftccad-server"]
TAILSCALE = "100.104.22.23"


def text(name: str) -> str:
    return (DEPLOY / name).read_text()


def setting(name: str, key: str) -> str:
    found = re.findall(rf"^{key}=(.*)$", text(name), re.M)
    assert len(found) == 1, (name, key)
    return found[0]


def unit(name: str) -> dict[str, list[str]]:
    values: dict[str, list[str]] = {}
    for line in text(name).splitlines():
        if "=" in line and not line.startswith("#"):
            key, _, value = line.partition("=")
            values.setdefault(key.strip(), []).append(value.strip())
    return values


@pytest.mark.parametrize("script", SCRIPTS)
def test_scripts_are_bash_that_parses_and_can_be_run(script):
    path = DEPLOY / script
    assert path.read_text().startswith("#!/bin/bash\n")
    assert os.access(path, os.X_OK)
    assert subprocess.run(["bash", "-n", str(path)]).returncode == 0
    assert "set -euo pipefail" in path.read_text()


@pytest.mark.skipif(shutil.which("shellcheck") is None, reason="shellcheck is not installed")
@pytest.mark.parametrize("script", SCRIPTS)
def test_scripts_pass_shellcheck(script):
    result = subprocess.run(["shellcheck", "-x", "--severity=warning", script], capture_output=True, text=True,
                            cwd=DEPLOY)
    assert result.returncode == 0, result.stdout


# ---- sudo ----

def test_sudoers_lets_the_server_run_only_run_cli_and_stop_cli_as_the_two_program_users():
    rules = [line for line in text("ftccad.sudoers").splitlines() if line.strip() and not line.startswith("#")]
    assert rules == [
        f'Defaults!{launch.RUN_CLI} env_keep += "{" ".join(launch.PRESERVED_ENV)}"',
        f"ftccad ALL = (ftccad-claude, ftccad-codex) NOPASSWD: {launch.RUN_CLI}, {launch.STOP_CLI}",
    ]


@pytest.mark.skipif(not os.path.exists("/usr/sbin/visudo"), reason="no visudo here")
def test_visudo_finds_no_mistake_in_the_sudoers_file(tmp_path):
    copy = tmp_path / "ftccad"
    copy.write_text(text("ftccad.sudoers"))
    copy.chmod(0o440)
    result = subprocess.run(["/usr/sbin/visudo", "-cf", str(copy)], capture_output=True, text=True)
    said = (result.stdout + result.stderr).lower()
    assert "syntax error" not in said and "parse error" not in said, said
    # Not root here: only the owner may be found wrong, never the content.
    assert result.returncode == 0 or "owned by" in said or "owner" in said, said


def test_run_cli_passes_on_only_what_sudo_keeps():
    assert setting("run-cli", "PASSED") == f'"{" ".join(launch.PRESERVED_ENV)}"'
    for paid in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "OPENAI_API_KEY", "CODEX_API_KEY"):
        assert paid not in setting("run-cli", "PASSED")
    assert "exec env -i " in text("run-cli")


def test_the_scripts_use_the_places_that_install_sh_makes():
    assert setting("run-cli", "RUN_DIR") == setting("stop-cli", "RUN_DIR") == "/run/ftccad"
    rules = [line for line in text("ftccad.tmpfiles").splitlines() if line and not line.startswith("#")]
    assert rules == ["d /run/ftccad 0755 root root -",   # one folder per program user, its own only
                     "d /run/ftccad/claude 0700 ftccad-claude ftccad-claude -",
                     "d /run/ftccad/codex 0700 ftccad-codex ftccad-codex -"]
    assert setting("run-cli", "EMPTY_DIR") == setting("install.sh", "EMPTY").replace("$OPT", "/opt/ftccad")
    assert setting("run-cli", "CLI_BIN_codex") == "/opt/ftccad/codex/current/codex"
    assert setting("run-cli", "CLI_BIN_claude") == "/opt/ftccad/claude/current/claude"
    assert launch.RUN_CLI == "/opt/ftccad/bin/run-cli" and launch.STOP_CLI == "/opt/ftccad/bin/stop-cli"
    assert launch.SUDO == "/usr/bin/sudo"


# ---- systemd ----

def test_the_service_runs_as_ftccad_after_tailscale_and_restarts_itself():
    service = unit("ftccad-server.service")
    assert service["User"] == ["ftccad"]
    assert service["ExecStart"] == ["/opt/ftccad/bin/ftccad-server serve"]
    assert "tailscaled.service" in service["After"][0] and "tailscaled.service" in service["Wants"][0]
    assert service["Restart"] == ["on-failure"] and int(service["RestartSec"][0]) >= 5
    assert service["WantedBy"] == ["multi-user.target"]
    for breaks_sudo in ("NoNewPrivileges", "ProtectSystem", "PrivateUsers", "RestrictSUIDSGID", "ProtectHome"):
        assert breaks_sudo not in service


def test_the_backup_runs_every_night_as_ftccad():
    timer, service = unit("ftccad-backup.timer"), unit("ftccad-backup.service")
    assert timer["OnCalendar"] == ["*-*-* 03:30:00"] and timer["Persistent"] == ["true"]
    assert service["User"] == ["ftccad"] and service["ExecStart"] == ["/opt/ftccad/bin/ftccad-server backup"]


def test_the_models_are_looked_at_every_night_as_root_away_from_the_backup():
    timer, service = unit("ftccad-models.timer"), unit("ftccad-models.service")
    assert timer["OnCalendar"] == ["*-*-* 04:30:00"] and timer["Persistent"] == ["true"]
    assert timer["WantedBy"] == ["timers.target"]
    assert service["Type"] == ["oneshot"] and "User" not in service   # the programs and the list are root's
    assert service["ExecStart"] == ["/opt/ftccad/bin/ftccad-server update-models --nightly"]
    # However it ends, what it had begun is put back and the server started; that takes a while.
    assert service["ExecStopPost"] == ["/opt/ftccad/bin/ftccad-server update-models --recover all"]
    assert int(service["TimeoutStopSec"][0]) >= 240
    # Never while the server is still starting: a server on its way up could miss the note of a change.
    assert "ftccad-server.service" in service["After"][0]


def test_the_longest_update_ends_within_the_time_systemd_gives_it():
    from ftccad_server import claude_release, doctor, switch
    service = unit("ftccad-models.service")
    hours = int(re.fullmatch(r"(\d+)h", service["TimeoutStartSec"][0]).group(1))
    # The program and 5 small files (download.py: each within twice its time and a minute), one long check for Claude,
    # and a short one for each of the 4 GPT lines (at most doctor.TRY_S and some more).
    downloads = 2 * claude_release.DOWNLOAD_S + 60 + 5 * (2 * 120 + 60)
    assert hours * 3600 > downloads + switch.DOCTOR_S + 4 * (doctor.TRY_S + 120)


def test_before_every_start_the_server_puts_back_a_change_that_was_cut_off():
    """"+": as root. If it fails, the server does not start."""
    assert unit("ftccad-server.service")["ExecStartPre"] == [
        "+/opt/ftccad/bin/ftccad-server update-models --recover server"]


def test_the_default_settings_work_and_leave_the_address_to_tailscale():
    env = {}
    for line in text("ftccad.env").splitlines():
        if line and not line.startswith("#"):
            key, _, value = line.partition("=")
            env[key] = value
    assert "FTCCAD_PUBLIC_HOST" not in env
    settings = Settings.from_env({**env, "FTCCAD_PUBLIC_HOST": TAILSCALE})
    assert (settings.public_port, settings.mcp_port, settings.max_jobs) == (8787, 8788, 2)
    assert str(settings.data_dir) == "/var/lib/ftccad/data" and env["FTCCAD_BACKUP_DIR"] == "/var/lib/ftccad/backups"


# ---- versions ----

def version(value: str) -> tuple[int, ...]:
    return tuple(int(part) for part in value.split("."))


def test_the_pinned_versions_are_not_older_than_the_server_accepts():
    assert version(setting("versions.env", "CODEX_VERSION")) >= MIN_VERSIONS["codex"] >= (0, 177, 1)
    # 2.1.354 is the first version whose `opus` and `sonnet` are the ones in models.json.
    assert version(setting("versions.env", "CLAUDE_VERSION")) >= MIN_VERSIONS["claude"] >= (2, 1, 354)


def test_the_pinned_python_is_one_the_server_takes():
    python = version(setting("versions.env", "PYTHON_VERSION"))
    needs = tomllib.loads((DEPLOY.parents[1] / "server" / "pyproject.toml").read_text())["project"]["requires-python"]
    assert needs == ">=3.12,<3.13" and python[:2] == (3, 12) and len(python) == 3


def test_the_downloads_have_pinned_checksums():
    for name in ("UV_SHA256", "CODEX_SHA256", "CODEX_HOST_SHA256", "CLAUDE_SHA256"):
        assert re.fullmatch(r"[0-9a-f]{64}", setting("versions.env", name)), name


def test_claude_code_comes_from_its_versioned_download_not_from_latest():
    install = text("install.sh")
    assert "claude.ai/install.sh" not in install and "/latest" not in install
    assert "claude install" not in install
    assert not re.search(r'(CLAUDE_\w+|claude)"?(/claude)?"?[ \t]+install\b', install)   # never `claude install`


def test_versions_are_pinned_in_one_place():
    install = text("install.sh")
    for name in ("UV_VERSION", "PYTHON_VERSION", "CLAUDE_VERSION", "CODEX_VERSION"):
        assert f"{name}=" not in install   # only read from versions.env
    assert not re.search(r"\b2\.1\.358\b|\b0\.177\.1\b|\b3\.12\.\d+\b|\b0\.13\.16\b|[0-9a-f]{64}", install)


# ---- install.sh --plan, with this computer's commands replaced ----

READ_ONLY = {
    "uname": 'case "$1" in -s) echo Linux;; -m) echo aarch64;; esac',
    "id": 'case "$1" in -u) echo 1000;; -un) echo mra;; *) echo "uid=1000(mra)";; esac',
    "getent": "exit 2",
    "tailscale": f'[ "$1 $2" = "ip -4" ] && echo {TAILSCALE}',
    "systemctl": 'case "$1" in is-active|is-enabled) exit 3;; esac; exit 99',
    "ss": "exit 0",
    "sha256sum": "exit 99",
    "flock": "exit 0",
    "gpgv": "exit 99",
}
CHANGING = ["useradd", "groupadd", "usermod", "install", "mkdir", "chmod", "chown", "ln", "cp", "mv", "rm", "curl",
            "tar", "visudo", "systemd-tmpfiles", "sudo", "runuser", "mktemp", "tee", "touch"]


@pytest.fixture
def jetson(tmp_path):
    """Stand-ins for the system's commands. Each notes how it was called."""
    stubs = tmp_path / "stubs"
    stubs.mkdir()
    log = tmp_path / "calls.log"
    for name in list(READ_ONLY) + CHANGING:
        body = READ_ONLY.get(name, "exit 99")
        (stubs / name).write_text(f'#!/bin/bash\necho "{name} $*" >> "{log}"\n{body}\n')
        (stubs / name).chmod(0o755)
    return {"path": f"{stubs}:/usr/bin:/bin", "log": log, "stubs": stubs}


def plan(jetson, *args):
    result = subprocess.run(["bash", str(DEPLOY / "install.sh"), *args], capture_output=True, text=True,
                            env={"PATH": jetson["path"], "HOME": "/nonexistent", "LANG": "C"}, cwd="/")
    calls = jetson["log"].read_text().splitlines() if jetson["log"].exists() else []
    return result, calls


def test_plan_lists_every_change_and_changes_nothing(jetson):
    result, calls = plan(jetson, "--plan")
    out = result.stdout
    assert result.returncode == 0, out + result.stderr
    changed = [call for call in calls if call.split()[0] in CHANGING or call.split()[:2] not in (
        ["uname", "-s"], ["uname", "-m"], ["id", "-u"], ["getent", "group"], ["getent", "passwd"],
        ["tailscale", "ip"], ["systemctl", "is-active"], ["systemctl", "is-enabled"], ["ss", "-ltnH"])]
    assert changed == []
    for needed in ("user ftccad:", "user ftccad-claude:", "user ftccad-codex:", "/opt/ftccad/python/bin",
                   "temporary folder", "/run/ftccad/claude", "/opt/ftccad/codex/current", "/opt/ftccad/claude/current",
                   "/opt/ftccad/empty/claude", "/var/lib/ftccad/data", "/var/lib/ftccad/backups", "/run/ftccad",
                   "uv 0.13.16", "Python 3.12.16", "Codex 0.177.1", "Claude Code 2.1.358",
                   "rust-v0.177.1/codex-aarch64-unknown-linux-musl.tar.gz", "/etc/sudoers.d/ftccad",
                   "rust-v0.177.1/codex-code-mode-host-aarch64-unknown-linux-musl.tar.gz",
                   "/opt/ftccad/codex/0.177.1/codex-code-mode-host",
                   "downloads.claude.ai/claude-code-releases/2.1.358/linux-arm64/claude",
                   "/opt/ftccad/claude/2.1.358/claude", "/var/lib/ftccad-claude/.local/bin/claude", "/var/lib/ftccad-codex/.codex",
                   "ftccad ALL = (ftccad-claude, ftccad-codex) NOPASSWD: /opt/ftccad/bin/run-cli, /opt/ftccad/bin/stop-cli",
                   "/etc/systemd/system/ftccad-server.service", "ftccad-backup.timer", "/etc/ftccad/ftccad.env",
                   "/etc/systemd/system/ftccad-models.service", "ftccad-models.timer enabled", "/var/lib/ftccad-models",
                   "/etc/ftccad/claude-mcp.json", "/usr/local/bin/ftccad-server", f"Tailscale address {TAILSCALE}",
                   "Nothing has been changed."):
        assert needed in out, needed
    assert " doing " not in out and "STOP" not in out
    assert "docker" not in out.lower()


def test_without_sudo_install_sh_refuses_and_changes_nothing(jetson):
    result, calls = plan(jetson)
    assert result.returncode != 0 and "sudo ./install.sh" in result.stderr
    assert not [call for call in calls if call.split()[0] in CHANGING]


def test_plan_on_a_computer_without_tailscale_says_install_would_stop(jetson):
    (jetson["stubs"] / "tailscale").write_text("#!/bin/bash\nexit 1\n")
    result, calls = plan(jetson, "--plan")
    assert result.returncode == 1
    assert "STOP    Tailscale has no address" in result.stdout and "would stop" in result.stdout


def test_plan_on_another_kind_of_computer_says_so(jetson):
    (jetson["stubs"] / "uname").write_text("#!/bin/bash\necho x86_64\n")
    result, _ = plan(jetson, "--plan")
    assert result.returncode == 1 and "STOP" in result.stdout


def test_a_port_in_use_stops_the_install(jetson):
    (jetson["stubs"] / "ss").write_text('#!/bin/bash\n[[ "$*" == *8787* ]] && echo "LISTEN 0 4096 0.0.0.0:8787"\nexit 0\n')
    result, _ = plan(jetson, "--plan")
    assert result.returncode == 1 and "Port 8787" in result.stdout


# ---- the ftccad-server command ----

@pytest.fixture
def wrapper(tmp_path, jetson):
    env_file = tmp_path / "ftccad.env"
    env_file.write_text("FTCCAD_DATA_DIR=/tmp/x\nFTCCAD_MAX_JOBS=2\n")
    venv_bin = tmp_path / "venv" / "bin"
    venv_bin.mkdir(parents=True)
    (venv_bin / "ftccad-server").write_text(
        '#!/bin/bash\necho "args: $*"; echo "host: ${FTCCAD_PUBLIC_HOST:-none}"; echo "jobs: $FTCCAD_MAX_JOBS"; pwd\n')
    (venv_bin / "ftccad-server").chmod(0o755)
    script = text("ftccad-server")
    script = script.replace("ENV_FILE=/etc/ftccad/ftccad.env", f"ENV_FILE={env_file}")
    script = script.replace("VENV=/opt/ftccad/venv", f"VENV={tmp_path / 'venv'}")
    script = script.replace("PATH=/usr/local/sbin:", f"PATH={jetson['stubs']}:/usr/local/sbin:")
    path = tmp_path / "ftccad-server"
    path.write_text(script)
    path.chmod(0o755)
    (jetson["stubs"] / "id").write_text('#!/bin/bash\necho ftccad\n')
    return {"path": path, "env_file": env_file}


def call(wrapper, jetson, *args):
    return subprocess.run([str(wrapper["path"]), *args], capture_output=True, text=True,
                          env={"PATH": jetson["path"]}, cwd="/")


def test_the_command_runs_the_server_with_the_settings_and_tailscales_address(wrapper, jetson):
    result = call(wrapper, jetson, "invite", "Sam Lee")
    assert result.stdout.splitlines() == ["args: invite Sam Lee", f"host: {TAILSCALE}", "jobs: 2", "/"]


def test_an_address_in_the_settings_is_kept(wrapper, jetson):
    wrapper["env_file"].write_text("FTCCAD_MAX_JOBS=1\nFTCCAD_PUBLIC_HOST=100.64.0.9\n")
    assert "host: 100.64.0.9" in call(wrapper, jetson, "doctor").stdout


def test_serve_without_a_tailscale_address_does_not_start(wrapper, jetson):
    (jetson["stubs"] / "tailscale").write_text("#!/bin/bash\nexit 1\n")
    (jetson["stubs"] / "sleep").write_text("#!/bin/bash\nexit 0\n")
    (jetson["stubs"] / "sleep").chmod(0o755)
    result = call(wrapper, jetson, "serve")
    assert result.returncode == 1 and "Tailscale" in result.stderr and "args:" not in result.stdout


def test_doctor_without_a_tailscale_address_still_runs_and_says_so(wrapper, jetson):
    (jetson["stubs"] / "tailscale").write_text("#!/bin/bash\nexit 1\n")
    assert "host: none" in call(wrapper, jetson, "doctor").stdout


def test_another_user_goes_through_sudo_as_ftccad(wrapper, jetson):
    (jetson["stubs"] / "id").write_text('#!/bin/bash\necho mra\n')
    call(wrapper, jetson, "add-laptop", "desk")
    assert f"sudo -u ftccad -- {wrapper['path'].resolve()} add-laptop desk" in jetson["log"].read_text()


# ---- update-models: the one command that stays root ----

@pytest.fixture
def as_root(wrapper, jetson):
    """The wrapper typed with sudo, and a python in the venv that says how it was started."""
    (jetson["stubs"] / "id").write_text('#!/bin/bash\ncase "$1" in -u) echo 0;; *) echo root;; esac\n')
    python = wrapper["env_file"].parent / "venv" / "bin" / "python"
    python.write_text('#!/bin/bash\necho "args: $*"\nenv | cut -d= -f1 | sort | tr "\\n" " "\necho\npwd\n')
    python.chmod(0o755)
    return wrapper


def test_update_models_runs_as_root_from_the_venv_with_nothing_of_the_callers_environment(as_root, jetson):
    as_root["env_file"].write_text("echo the settings were run as root\n")   # they are not needed, so not read
    result = subprocess.run([str(as_root["path"]), "update-models", "--check"], capture_output=True, text=True, cwd="/tmp",
                            env={"PATH": jetson["path"], "PYTHONPATH": "/tmp/evil", "BASH_ENV": "", "LD_PRELOAD": ""})
    args, names, folder = result.stdout.splitlines()
    assert args == "args: -I -m ftccad_server.update --check" and folder == "/"
    assert set(names.split()) <= {"PATH", "HOME", "LANG", "LC_ALL", "PWD", "SHLVL", "_"}
    assert "sudo" not in (jetson["log"].read_text() if jetson["log"].exists() else "")


def test_update_models_without_sudo_says_how(as_root, jetson):
    (jetson["stubs"] / "id").write_text('#!/bin/bash\ncase "$1" in -u) echo 1000;; *) echo mra;; esac\n')
    result = call(as_root, jetson, "update-models", "--check")
    assert result.returncode == 1 and result.stdout == ""
    assert result.stderr == "Run it with sudo: sudo ftccad-server update-models --check\n"


@pytest.mark.parametrize("args", [["doctor", "update-models"], ["invite", "update-models"], ["update-models-x"], []])
def test_every_other_command_still_leaves_root_behind(as_root, jetson, args):
    call(as_root, jetson, *args)
    assert f"sudo -u ftccad -- {as_root['path'].resolve()} {' '.join(args)}".rstrip() in jetson["log"].read_text()


# ---- Important 1: root never works through a link in a folder a service user owns ----

PLACES = ("OPT", "ETC", "SUDOERS", "UNITS", "TMPFILES", "LINK", "HOME_SERVER", "HOME_CLAUDE", "HOME_CODEX", "MODELS_STATE")


@pytest.fixture
def places(tmp_path, jetson):
    """install.sh with its places in tmp_path, and the three users there already."""
    root = tmp_path / "root"
    paths = {name: root / name.lower() for name in PLACES}
    for home in ("HOME_SERVER", "HOME_CLAUDE", "HOME_CODEX"):
        paths[home].mkdir(parents=True)
    block = "".join(f"{name}={paths[name]}\n" for name in PLACES)
    script, count = re.subn(r"(?s)# ---- places.*?# ---- end of places ----\n", block, text("install.sh"))
    assert count == 1
    folder = tmp_path / "repo" / "deploy" / "jetson"   # it reads versions.env and the rest beside itself
    shutil.copytree(DEPLOY, folder)
    copy = folder / "install.sh"
    copy.write_text(script)
    (jetson["stubs"] / "getent").write_text(f'#!/bin/bash\necho "getent $*" >> "{jetson['log']}"\nexit 0\n')
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "settings.json").write_text("{}")
    return {"paths": paths, "script": copy, "outside": outside}


LINKED = [("HOME_SERVER", "data"), ("HOME_SERVER", "backups"), ("HOME_CLAUDE", ".local"),
          ("HOME_CODEX", ".local"), ("HOME_CODEX", ".codex"), ("HOME_CLAUDE", ".claude/settings.json")]


def run_install(places, jetson, *args, root=False):
    if root:
        (jetson["stubs"] / "id").write_text('#!/bin/bash\ncase "$1" in -u) echo 0;; *) echo root;; esac\n')
    result = subprocess.run(["bash", str(places["script"]), *args], capture_output=True, text=True,
                            env={"PATH": jetson["path"], "HOME": "/nonexistent", "LANG": "C"}, cwd="/")
    calls = jetson["log"].read_text().splitlines() if jetson["log"].exists() else []
    return result, [call for call in calls if call.split()[0] in CHANGING]


@pytest.mark.parametrize("home, inside", LINKED)
@pytest.mark.parametrize("root", [False, True])
def test_a_link_in_a_service_users_folder_stops_the_install_before_any_change(places, jetson, home, inside, root):
    link = places["paths"][home] / inside
    link.parent.mkdir(parents=True, exist_ok=True)
    target = places["outside"] / ("settings.json" if inside.endswith(".json") else "")
    link.symlink_to(target)
    before = sorted(p.name for p in places["outside"].iterdir())
    result, changed = run_install(places, jetson, *([] if root else ["--plan"]), root=root)
    assert result.returncode == 1
    assert f"{link} is a link" in result.stdout
    assert changed == []
    assert sorted(p.name for p in places["outside"].iterdir()) == before
    assert (places["outside"] / "settings.json").read_text() == "{}"
    if root:
        assert "nothing was changed" in result.stderr


def test_without_links_the_plan_goes_through(places, jetson):
    result, changed = run_install(places, jetson, "--plan")
    assert result.returncode == 0, result.stdout + result.stderr
    assert changed == [] and "is a link" not in result.stdout


def test_steps_in_a_service_users_folders_run_as_that_user():
    """Every change in a service user's home goes through `as_user`, never as root."""
    script = text("install.sh")
    for function in ("user_dir", "link_for_login", "claude_settings", "home_mode"):
        body = re.search(rf"(?s)\n{function}\(\) \{{\n(.*?)\n\}}\n", script)
        assert body, function
        for line in body.group(1).splitlines():
            if re.search(r"\b(install|mkdir|chmod|chown|ln|python)\b", line) and "local " not in line:
                assert "as_user" in line, (function, line)


# ---- install.sh and what the nightly update has done ----

def installed_claude(places, version, whole=True):
    folder = places["paths"]["OPT"] / "claude"
    (folder / version).mkdir(parents=True)
    if whole:
        (folder / version / "claude").write_text("#!/bin/sh\n")
        (folder / version / "claude").chmod(0o755)
    (folder / "current").symlink_to(version)


def claude_line(places, jetson) -> str:
    result, changed = run_install(places, jetson, "--plan")
    assert result.returncode == 0 and changed == [], result.stdout + result.stderr
    [line] = [line for line in result.stdout.splitlines() if re.match(r"  (ok|change) +Claude Code ", line)]
    return " ".join(line.split())


@pytest.mark.parametrize("version", ["2.1.1000", "2.2.0", "10.0.0"])
def test_the_plan_keeps_a_newer_claude_code_that_the_nightly_update_installed(places, jetson, version):
    installed_claude(places, version)
    assert claude_line(places, jetson) == (f"ok Claude Code {version} is newer than the pinned 2.1.358: the nightly update "
                                           "installed it after its checks, so it is kept")


@pytest.mark.parametrize("version, whole", [("2.1.99", True), ("2.1.346", True), ("2.1.1000", False), ("9.x", True)])
def test_an_older_or_broken_claude_code_is_replaced_by_the_pinned_one(places, jetson, version, whole):
    installed_claude(places, version, whole)
    assert claude_line(places, jetson).startswith("change Claude Code 2.1.358 from https://downloads.claude.ai/")


def test_an_install_waits_for_an_update_that_is_at_work(places, jetson):
    places["paths"]["MODELS_STATE"].mkdir(parents=True)
    (jetson["stubs"] / "flock").write_text(f'#!/bin/bash\necho "flock $*" >> "{jetson['log']}"\nexit 1\n')
    result, changed = run_install(places, jetson, root=True)
    assert result.returncode == 1 and changed == []
    assert "models is being checked now" in result.stderr and "nothing was changed" in result.stderr
    assert "flock -n 9" in jetson["log"].read_text()


@pytest.mark.parametrize("before", [None, 0o644])
def test_an_install_leaves_a_lock_that_only_root_can_open(places, jetson, before):
    lock = places["paths"]["MODELS_STATE"] / "lock"
    lock.parent.mkdir(parents=True)
    if before is not None:
        lock.touch(before)
    (jetson["stubs"] / "flock").write_text("#!/bin/bash\nexit 0\n")
    (jetson["stubs"] / "chmod").write_text("#!/bin/bash\nexec /bin/chmod \"$@\"\n")
    run_install(places, jetson, root=True)
    assert lock.stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize("note", ["switch.json", "start.json"])
def test_an_install_first_puts_back_an_update_that_was_cut_off(places, jetson, note):
    state, venv = places["paths"]["MODELS_STATE"], places["paths"]["OPT"] / "venv" / "bin"
    state.mkdir(parents=True)
    venv.mkdir(parents=True)
    (state / note).write_text("{}")
    (venv / "python").write_text(f'#!/bin/bash\necho "python $*" >> "{jetson["log"]}"\nexit 1\n')
    (venv / "python").chmod(0o755)
    result, _ = run_install(places, jetson, "--plan")
    assert "an update of the models that was cut off is put back first" in result.stdout
    assert "--recover" not in jetson["log"].read_text()
    result, changed = run_install(places, jetson, root=True)
    assert result.returncode == 1 and changed == [] and "nothing was changed" in result.stderr
    calls = jetson["log"].read_text()
    assert "python -I -m ftccad_server.update --recover all" in calls and "flock" not in calls


def test_the_nightly_update_is_switched_on_only_after_the_server_was_restarted():
    """An older server does not know the updater's question whether a job runs."""
    script = text("install.sh")
    assert script.index("systemctl restart ftccad-server.service") < script.index("enable_now ftccad-models.timer")


def test_install_sh_and_the_updater_use_the_same_places():
    from ftccad_server.models import UPDATED_FILE
    from ftccad_server.switch import Places
    places = Places()
    assert setting("install.sh", "OPT") == str(places.opt) and setting("install.sh", "ETC") == str(places.etc)
    assert setting("install.sh", "MODELS_STATE") == str(places.state) and places.models == UPDATED_FILE
    assert setting("install.sh", "HOME_CLAUDE") == str(places.homes / "ftccad-claude")
    assert setting("install.sh", "HOME_CODEX") == str(places.homes / "ftccad-codex")


# ---- minors 5 and 6 ----

def test_uv_reads_no_config_and_writes_only_under_opt():
    script = text("install.sh")
    uv_env = re.search(r"uv_env\(\) \{(.*?)\}", script).group(1)
    for setting in ("UV_NO_CONFIG=1", 'UV_PYTHON_BIN_DIR="$PYTHONS/bin"', 'UV_PYTHON_INSTALL_DIR="$PYTHONS"',
                    "UV_NO_CACHE=1"):
        assert setting in uv_env


def test_the_install_ends_by_making_the_first_mentor():
    says = [line for line in text("install.sh").splitlines() if line.startswith("say ")]
    assert says[-1] == ('say "  5. Make the first mentor (you):          '
                        'ftccad-server invite \\"NAME\\" --role mentor    (prints a code)"')
    assert "add-laptop" not in text("install.sh")


def test_temporary_folders_go_away_on_any_exit():
    script = text("install.sh")
    assert script.count("mktemp") == 1 and "trap 'rm -rf \"$WORK\"' EXIT" in script


def test_a_rerun_always_reloads_systemd_and_restarts_a_running_server():
    script = text("install.sh")
    assert "RELOAD" not in script
    reload = script.index("systemctl daemon-reload")
    assert script.rfind("if", 0, reload) == script.rfind("if [ $PLAN = 0 ]", 0, reload)
    restart = script[script.index("running ftccad-server.service"):]
    assert "CHANGES" not in restart.split("fi\n")[0]


# ---- R72: Codex and its tool host, downloaded and checked (install.sh's own functions, on a fake release) ----

CODEX_FILES = {"codex": "codex-aarch64-unknown-linux-musl", "host": "codex-code-mode-host-aarch64-unknown-linux-musl"}
INSTALLED_AS = {"codex": "codex", "host": "codex-code-mode-host"}


def install_functions() -> str:
    """Every function of install.sh, and none of its steps."""
    script = text("install.sh")
    found = re.findall(r"(?ms)^\w+\(\) \{ [^\n]*\}$|^\w+\(\) \{(?: #[^\n]*)?\n.*?^\}$", script)
    assert any(f.startswith("get_codex()") for f in found) and any(f.startswith("codex_ok()") for f in found)
    return "\n".join(found)


def sha256(path: Path) -> str:
    import hashlib
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture
def release(tmp_path, jetson):
    """Codex's GitHub release as files, a curl that serves them, and an `install` that only copies."""
    folder = tmp_path / "release"
    folder.mkdir()
    pins = {}
    for key, asset in CODEX_FILES.items():
        binary = tmp_path / "build" / asset
        binary.parent.mkdir(exist_ok=True)
        binary.write_text(f"#!/bin/sh\necho {key}\n")
        with tarfile.open(folder / f"{asset}.tar.gz", "w:gz") as tar:
            tar.add(binary, arcname=asset)
        pins[key] = sha256(folder / f"{asset}.tar.gz")
    stubs = jetson["stubs"]
    (stubs / "curl").write_text(f"""#!/bin/bash
out=; url=
while [ $# -gt 0 ]; do case $1 in -o) out=$2; shift 2;; -*) shift;; *) url=$1; shift;; esac; done
echo "curl $url" >> "{jetson['log']}"
file="{folder}/$(basename "$url")"
[ -f "$file" ] || exit 22
if [ -n "$out" ]; then cp "$file" "$out"; else cat "$file"; fi
""")
    (stubs / "install").write_text(f"""#!/bin/bash
echo "install $*" >> "{jetson['log']}"
for arg; do src=$dst; dst=$arg; done
mkdir -p "$(dirname "$dst")" && cp "$src" "$dst" && chmod 755 "$dst"
""")
    for name in CHANGING:   # the real ones, in the test's own folders; only curl and install stand in
        if name not in ("curl", "install"):
            (stubs / name).unlink()
    if shutil.which("sha256sum", path="/usr/bin:/bin") is None:   # macOS has it in /sbin only, or not at all
        (stubs / "sha256sum").write_text('#!/bin/bash\nexec shasum -a 256 "$@"\n')
    else:
        (stubs / "sha256sum").unlink()
    for stub in stubs.iterdir():
        stub.chmod(0o755)
    venv = tmp_path / "venv" / "bin"
    venv.mkdir(parents=True)
    (venv / "python").symlink_to(sys.executable)
    opt = tmp_path / "opt"
    published = {key: pins[key] for key in CODEX_FILES}
    return {"folder": folder, "pins": pins, "published": published, "opt": opt, "tmp": tmp_path}


def publish(release):
    version = setting("versions.env", "CODEX_VERSION")
    assets = [{"name": f"{asset}.tar.gz", "digest": f"sha256:{release['published'][key]}"}
              for key, asset in CODEX_FILES.items() if release["published"][key] is not None]
    import json
    (release["folder"] / f"rust-v{version}").write_text(json.dumps({"assets": assets}))


def get_codex(release, jetson):
    publish(release)
    work = release["tmp"] / "work"
    work.mkdir(exist_ok=True)
    codex_lines = "\n".join(re.findall(r"(?m)^CODEX_\w+=.*$", text("install.sh")))
    harness = f"""set -euo pipefail
. "{DEPLOY / 'versions.env'}"
CODEX_SHA256={release['pins']['codex']}
CODEX_HOST_SHA256={release['pins']['host']}
OPT="{release['opt']}"; VENV="{release['tmp'] / 'venv'}"; WORK="{work}"; PLAN=0
{codex_lines}
{install_functions()}
if codex_ok; then echo "ok before"; fi
get_codex
if codex_ok; then echo "ok after"; fi
"""
    result = subprocess.run(["bash", "-c", harness], capture_output=True, text=True,
                            env={"PATH": jetson["path"], "HOME": "/nonexistent", "LANG": "C"}, cwd="/")
    calls = jetson["log"].read_text().splitlines() if jetson["log"].exists() else []
    return result, calls


def test_every_download_of_install_sh_stops_at_its_limit(release, jetson):
    script = text("install.sh")
    assert re.findall(r"(?m)^(?!#).*\bcurl -.*$", script) == [re.search(r"(?m)^ +curl -fsSL .*$", script).group()]
    (jetson["stubs"] / "curl").write_text("#!/bin/bash\nhead -c 9000000 /dev/zero\n")
    file = release["tmp"] / "file"
    harness = f"set -euo pipefail\n{install_functions()}\ndownload https://example.com/x '{file}' "
    for limit, code in ((2, 23), (9, 0), ("", 0)):
        result = subprocess.run(["bash", "-c", harness + str(limit)], env={"PATH": jetson["path"], "LANG": "C"})
        assert (result.returncode == 0) is (code == 0) and file.stat().st_size == (2_000_000 if code else 9_000_000)


def test_codex_and_its_tool_host_come_from_the_release_checked_and_owned_by_root(release, jetson):
    result, calls = get_codex(release, jetson)
    assert result.returncode == 0, result.stdout + result.stderr
    version = setting("versions.env", "CODEX_VERSION")
    folder = release["opt"] / "codex" / version
    for key, asset in CODEX_FILES.items():
        assert f"curl https://github.com/openai/codex/releases/download/rust-v{version}/{asset}.tar.gz" in calls
        assert (folder / INSTALLED_AS[key]).read_text() == f"#!/bin/sh\necho {key}\n"
        assert [c for c in calls if c.startswith("install ") and c.endswith(f"/{asset} {folder / INSTALLED_AS[key]}")
                and " -m 0755 -o root -g root " in c], calls
    assert os.readlink(release["opt"] / "codex" / "current") == version
    assert result.stdout.count("SHA-256 checked") == 2
    assert "ok before" not in result.stdout and "ok after" in result.stdout


def test_an_install_without_the_tool_host_gets_it_on_the_next_run(release, jetson):
    version = setting("versions.env", "CODEX_VERSION")
    folder = release["opt"] / "codex" / version
    folder.mkdir(parents=True)
    (folder / "codex").write_text("#!/bin/sh\n")
    (folder / "codex").chmod(0o755)
    (release["opt"] / "codex" / "current").symlink_to(version)
    result, _ = get_codex(release, jetson)
    assert result.returncode == 0, result.stderr
    assert "ok before" not in result.stdout and "ok after" in result.stdout
    assert (folder / "codex-code-mode-host").read_text() == "#!/bin/sh\necho host\n"


@pytest.mark.parametrize("key", list(CODEX_FILES))
@pytest.mark.parametrize("wrong", ["published", "pinned", "not published"])
def test_a_file_that_does_not_match_its_checksums_is_refused_and_nothing_is_installed(release, jetson, key, wrong):
    if wrong == "published":
        release["published"][key] = "0" * 64
    elif wrong == "pinned":
        release["pins"][key] = "1" * 64
    else:
        release["published"][key] = None
    result, calls = get_codex(release, jetson)
    asset = CODEX_FILES[key]
    assert result.returncode == 1
    expected = {"published": "0" * 64 + " as published: not installed.",
                "pinned": "1" * 64 + " as pinned in versions.env: not installed.",
                "not published": f"GitHub gave no SHA-256 for {asset}.tar.gz: not installed."}[wrong]
    assert expected in result.stderr and asset in result.stderr
    assert not [c for c in calls if c.startswith("install ")]
    assert not (release["opt"] / "codex").exists()


@pytest.mark.parametrize("key", list(CODEX_FILES))
@pytest.mark.parametrize("inside", ["nothing of that name", "a link"])
def test_a_release_file_without_the_program_in_it_is_refused(release, jetson, key, inside):
    asset = CODEX_FILES[key]
    tarball = release["folder"] / f"{asset}.tar.gz"
    with tarfile.open(tarball, "w:gz") as tar:
        if inside == "a link":
            member = tarfile.TarInfo(asset)
            member.type, member.linkname = tarfile.SYMTYPE, "/etc/passwd"
        else:
            member = tarfile.TarInfo("README")
        tar.addfile(member)
    release["pins"][key] = release["published"][key] = sha256(tarball)
    result, calls = get_codex(release, jetson)
    assert result.returncode == 1
    assert {"nothing of that name": f"{asset}.tar.gz holds no file {asset}: not installed.",
            "a link": f"{asset} in {asset}.tar.gz is not a plain file: not installed."}[inside] in result.stderr
    assert not [c for c in calls if c.startswith("install ")]
    assert not (release["opt"] / "codex").exists()


# ---- R70: the server's packages from PyPI, locked with their SHA-256 ----

SERVER = DEPLOY.parents[1] / "server"
LOCKS = {"packages": SERVER / "requirements-jetson.lock", "build": SERVER / "requirements-jetson-build.lock"}


def locked(path: Path) -> dict[str, tuple[str, list[str]]]:
    """name: (version, hashes) of each package of a lock written by `uv pip compile --generate-hashes`."""
    packages = {}
    for block in re.split(r"\n(?=[A-Za-z0-9])", path.read_text()):
        found = re.match(r"([A-Za-z0-9._-]+)==(\S+) \\\n", block)
        if found:
            packages[found.group(1).lower()] = (found.group(2), re.findall(r"--hash=sha256:([0-9a-f]{64})", block))
    return packages


def test_every_package_the_server_needs_is_locked_with_its_sha256():
    from packaging.requirements import Requirement
    lock = locked(LOCKS["packages"])
    text_lock = LOCKS["packages"].read_text()
    assert "--python-platform aarch64-manylinux_2_35 --python-version 3.12.16" in text_lock   # the Jetson's
    assert setting("versions.env", "PYTHON_VERSION") == "3.12.16"
    assert "--only-binary :all:" in text_lock and "--generate-hashes" in text_lock
    requirement_lines = [line for line in text_lock.splitlines() if line and not line.startswith((" ", "#", "--"))]
    assert len(requirement_lines) == len(lock) > 20
    for name, (version, hashes) in lock.items():
        assert hashes, name
    project = tomllib.loads((SERVER / "pyproject.toml").read_text())
    for dependency in project["project"]["dependencies"]:
        requirement = Requirement(dependency)
        assert requirement.name.lower() in lock, dependency
        assert requirement.specifier.contains(lock[requirement.name.lower()][0]), (dependency, lock[requirement.name.lower()])
    build = locked(LOCKS["build"])
    assert list(build) == ["setuptools"] and build["setuptools"][1]
    for needed in project["build-system"]["requires"]:
        assert Requirement(needed).specifier.contains(build["setuptools"][0]), needed


@pytest.fixture
def server_install(tmp_path, jetson):
    """install.sh's install_server, with a uv that only notes how it was called."""
    repo = tmp_path / "repo"
    shutil.copytree(SERVER / "src", repo / "server" / "src", ignore=shutil.ignore_patterns("__pycache__", "*.egg-info"))
    for name in ("pyproject.toml", LOCKS["packages"].name, LOCKS["build"].name):
        shutil.copy(SERVER / name, repo / "server" / name)
    stubs = jetson["stubs"]
    for name in CHANGING:   # the real ones; only uv stands in
        (stubs / name).unlink()
    (stubs / "sha256sum").unlink()
    if shutil.which("sha256sum", path="/usr/bin:/bin") is None:
        (stubs / "sha256sum").write_text('#!/bin/bash\nexec shasum -a 256 "$@"\n')
        (stubs / "sha256sum").chmod(0o755)
    uv = tmp_path / "uv"
    uv.write_text(f'#!/bin/bash\necho "uv $*" >> "{jetson["log"]}"\n[ "$1 $2" != "pip check" ] || exit "${{CHECK:-0}}"\n'
                  '[ "$1 $2" != "pip install" ] || exit "${BUILD:-0}"\n')
    uv.chmod(0o755)
    (tmp_path / "venv").mkdir()
    places = "\n".join(re.findall(r"(?m)^(?:LOCK|BUILD_LOCK|SOURCE_STAMP)=.*$", text("install.sh")))
    prefix = f"""set -euo pipefail
REPO="{repo}"; VENV="{tmp_path / 'venv'}"; UV="{uv}"; WORK="{tmp_path}/work-$$"; PYTHONS="{tmp_path / 'python'}"
{places}
{install_functions()}
mkdir "$WORK"
"""
    first_install = """server_ok && echo "ok before"
install_server
server_ok && echo "ok after"
echo "x" >> "$LOCK"
server_ok || echo "a changed lock is installed again"
"""

    def run(steps=first_install, **env):
        result = subprocess.run(["bash", "-c", prefix + steps], capture_output=True, text=True, cwd="/",
                                env={"PATH": jetson["path"], "HOME": "/nonexistent", "LANG": "C", **env})
        calls = [c for c in jetson["log"].read_text().splitlines() if c.startswith("uv ")] if jetson["log"].exists() else []
        return result, calls
    return {"run": run, "repo": repo, "venv": tmp_path / "venv"}


def test_the_server_gets_exactly_the_locked_packages_checked_and_nothing_unlocked(server_install):
    result, calls = server_install["run"]()
    assert result.returncode == 0, result.stdout + result.stderr
    server = server_install["repo"] / "server"
    python = server_install["venv"] / "bin" / "python"
    assert calls[0] == f"uv pip sync --python {python} --require-hashes --only-binary :all: {server}/requirements-jetson.lock"
    install = calls[1].split()
    assert install[:3] == ["uv", "pip", "install"] and "--no-deps" in install and "--require-build-hashes" in install
    assert install[install.index("--build-constraints") + 1] == f"{server}/requirements-jetson-build.lock"
    assert install[install.index("--reinstall-package") + 1] == "ftccad-server"
    assert calls[2] == f"uv pip check --python {python}" and len(calls) == 3
    assert "ok before" not in result.stdout and "ok after" in result.stdout
    assert "a changed lock is installed again" in result.stdout


def test_packages_that_do_not_fit_together_stop_the_install_and_it_is_tried_again(server_install):
    result, calls = server_install["run"](CHECK="1")
    assert result.returncode == 1
    assert "the server's packages do not fit together" in result.stderr
    assert not (server_install["venv"] / "ftccad-source.sha256").exists()


def test_a_failed_build_leaves_no_stamp_so_the_old_source_is_installed_again(server_install):
    """Review of Task 12: the sync removes the installed server first; its old stamp must go with it."""
    steps = 'server_ok || { echo "installing"; install_server; }\nserver_ok && echo "ok after"\n'
    result, _ = server_install["run"](steps)
    assert result.returncode == 0 and "installing" in result.stdout and "ok after" in result.stdout, result.stderr
    stamp = server_install["venv"] / "ftccad-source.sha256"
    assert stamp.exists()
    source = server_install["repo"] / "server" / "src" / "ftccad_server" / "__init__.py"
    before = source.read_text()
    source.write_text(before + "# a newer server\n")
    result, _ = server_install["run"](steps, BUILD="1")   # the newer server does not build
    assert result.returncode != 0 and "installing" in result.stdout
    assert not stamp.exists()
    source.write_text(before)   # back to the commit that was installed
    result, calls = server_install["run"](steps)
    assert result.returncode == 0, result.stderr
    assert "installing" in result.stdout and "ok after" in result.stdout
    assert calls[-3].startswith("uv pip sync ") and calls[-2].startswith("uv pip install ") and calls[-1].startswith("uv pip check ")
