"""The files of deploy/jetson. What only the Jetson can show (the users, sudo, systemd, the real
programs) is in deploy/jetson/README.md; here: that they agree with the server and with each other,
and that `install.sh --plan` changes nothing."""
import os
import re
import shutil
import subprocess
import sys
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
    assert text("ftccad.tmpfiles").splitlines()[-1] == "d /run/ftccad 1770 root ftccad-cli -"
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
    assert version(setting("versions.env", "CLAUDE_VERSION")) >= MIN_VERSIONS["claude"]


def test_the_pinned_python_is_one_the_server_takes():
    python = version(setting("versions.env", "PYTHON_VERSION"))
    needs = tomllib.loads((DEPLOY.parents[1] / "server" / "pyproject.toml").read_text())["project"]["requires-python"]
    assert needs == ">=3.12,<3.13" and python[:2] == (3, 12) and len(python) == 3


def test_the_downloads_have_pinned_checksums():
    for name in ("UV_SHA256", "CODEX_SHA256", "CLAUDE_SHA256"):
        assert re.fullmatch(r"[0-9a-f]{64}", setting("versions.env", name)), name


def test_claude_code_comes_from_its_versioned_download_not_from_latest():
    install = text("install.sh")
    assert "claude.ai/install.sh" not in install and "/latest" not in install and " install " not in install.replace(
        "install -", "").replace("pip install", "").replace("python install", "")


def test_versions_are_pinned_in_one_place():
    install = text("install.sh")
    for name in ("UV_VERSION", "PYTHON_VERSION", "CLAUDE_VERSION", "CODEX_VERSION"):
        assert f"{name}=" not in install   # only read from versions.env
    assert not re.search(r"\b2\.1\.346\b|\b0\.177\.1\b|\b3\.12\.\d+\b|\b0\.13\.16\b|[0-9a-f]{64}", install)


# ---- install.sh --plan, with this computer's commands replaced ----

READ_ONLY = {
    "uname": 'case "$1" in -s) echo Linux;; -m) echo aarch64;; esac',
    "id": 'case "$1" in -u) echo 1000;; -un) echo mra;; *) echo "uid=1000(mra)";; esac',
    "getent": "exit 2",
    "tailscale": f'[ "$1 $2" = "ip -4" ] && echo {TAILSCALE}',
    "systemctl": 'case "$1" in is-active|is-enabled) exit 3;; esac; exit 99',
    "ss": "exit 0",
    "sha256sum": "exit 99",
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
    for needed in ("user ftccad:", "user ftccad-claude:", "user ftccad-codex:", "group ftccad-cli",
                   "/opt/ftccad/empty/claude", "/var/lib/ftccad/data", "/var/lib/ftccad/backups", "/run/ftccad",
                   "uv 0.13.16", "Python 3.12.16", "Codex 0.177.1", "Claude Code 2.1.346",
                   "rust-v0.177.1/codex-aarch64-unknown-linux-musl.tar.gz", "/etc/sudoers.d/ftccad",
                   "downloads.claude.ai/claude-code-releases/2.1.346/linux-arm64/claude",
                   "/opt/ftccad/claude/2.1.346/claude", "/var/lib/ftccad-claude/.local/bin/claude", "/var/lib/ftccad-codex/.codex",
                   "ftccad ALL = (ftccad-claude, ftccad-codex) NOPASSWD: /opt/ftccad/bin/run-cli, /opt/ftccad/bin/stop-cli",
                   "/etc/systemd/system/ftccad-server.service", "ftccad-backup.timer", "/etc/ftccad/ftccad.env",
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
    result = call(wrapper, jetson, "add-laptop", "desk")
    assert result.stdout.splitlines() == ["args: add-laptop desk", f"host: {TAILSCALE}", "jobs: 2", "/"]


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
