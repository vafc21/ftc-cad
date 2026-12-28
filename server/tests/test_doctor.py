"""`ftccad-server doctor`: the checks of an installed server. The AI programs and the computer are stubs."""
import json
import os
import sqlite3
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

import ftccad_server.doctor as doctor
from fake_cli import fake_adapters
from ftccad_server.adapters import CODEX_ALLOWED_FEATURES, CODEX_DISABLED_FEATURES, claude_mcp_config
from ftccad_server.doctor import Check, report, run_checks
from ftccad_server.launch import local_launcher
from ftccad_server.store import Store

NOW = datetime(2026, 12, 17, 20, 10, tzinfo=UTC)
TAILSCALE = "100.104.22.23"
EMAIL = "someone@example.com"
SECRET = "sk-proj-very-secret"


def features(on=(), off=()) -> str:
    """As `codex features list` prints them."""
    rows = [(name, "true") for name in on] + [(name, "false") for name in off]
    return "".join(f"{name:<40} {'stable':<18} {state}\n" for name, state in sorted(rows))


GOOD_FEATURES = features(on=(*CODEX_ALLOWED_FEATURES, "unified_exec"),
                         off=[f for f in CODEX_DISABLED_FEATURES if f != "unified_exec"] + ["js_repl", "memories"])

GOOD = {
    ("claude", "--version"): (0, "2.1.358 (Claude Code)\n"),
    ("claude", "auth", "status"): (0, json.dumps({"loggedIn": True, "authMethod": "claude.ai", "email": EMAIL})),
    ("codex", "--version"): (0, "codex-cli 0.177.1\n"),
    ("codex", "login", "status"): (0, "Logged in using ChatGPT\n"),
    ("codex", "features", "list"): (0, GOOD_FEATURES),
}


class Programs:
    """The launcher: the commands of `doctor` get the answers given, anything else (the usage checks
    of fake_cli.py) really runs."""

    def __init__(self, **changes):
        self.answers = dict(GOOD)
        for key, answer in changes.items():
            self.answers[tuple(key.split("_"))] = answer
        self.started = []

    async def __call__(self, job_id, cli, argv, env):
        self.started.append((cli, argv))
        if argv[0] not in ("claude", "codex"):
            return await local_launcher(job_id, cli, argv, env)
        assert argv[0] == cli
        matching = [self.answers[k] for k in sorted(self.answers, key=len) if tuple(argv[:len(k)]) == k]
        for answer in matching:
            if isinstance(answer, BaseException):   # stands for every command of that program
                raise answer
        answer = matching[-1]
        code, out = answer
        return await local_launcher(job_id, cli, [sys.executable, "-c", (
            f"import sys; sys.stdout.write({out!r}); sys.stderr.write({out[-200:]!r}); sys.exit({code})")],
            {"PATH": os.environ["PATH"]})


class Machine:
    def __init__(self, tailscale=TAILSCALE + "\n", available_kb=5_900_000, ps=None,
                 codex_host=Path("/opt/ftccad/codex/0.177.1/codex-code-mode-host")):
        self.tailscale, self.available_kb, self.host = tailscale, available_kb, codex_host
        self.ps = ps or " 120000 python3\n 4900000 llama-server\n 300000 gnome-shell\n 2000 bash\n"

    def codex_host(self):
        return self.host

    async def run(self, argv):
        if argv[:3] == ["tailscale", "ip", "-4"]:
            return (0, self.tailscale) if self.tailscale is not None else (1, "")
        if argv[0] == "ps":
            return 0, self.ps
        raise AssertionError(argv)

    def meminfo(self):
        return f"MemTotal:        7633920 kB\nMemFree:          200000 kB\nMemAvailable:   {self.available_kb} kB\n"


@pytest.fixture
def setup(tmp_path):
    data = tmp_path / "data"
    backups = tmp_path / "backups"
    Store(data / "ftccad.db")
    backups.mkdir()
    (backups / "ftccad-20261217-033000.db").write_bytes(b"x")
    config = tmp_path / "claude-mcp.json"
    config.write_text(json.dumps(claude_mcp_config(8788)))
    adapters = fake_adapters("plate", 8788)
    adapters["claude"].mcp_config = str(config)
    env = {"FTCCAD_DATA_DIR": str(data), "FTCCAD_BACKUP_DIR": str(backups), "FTCCAD_PUBLIC_HOST": TAILSCALE}
    return {"env": env, "adapters": adapters, "config": config, "backups": backups, "data": data}


async def check(setup, programs=None, machine=None, **env):
    return await run_checks({**setup["env"], **env}, setup["adapters"], programs or Programs(), machine or Machine(), NOW)


def named(checks, name) -> Check:
    found = [c for c in checks if c.name == name]
    assert len(found) == 1, [c.name for c in checks]
    return found[0]


def failed(checks):
    return {c.name: c.text for c in checks if c.status == "fail"}


# ---- all good ----

async def test_everything_in_order_passes_and_says_the_address_to_type(setup):
    checks = await check(setup)
    assert failed(checks) == {}
    assert {c.status for c in checks} == {"ok"}, [(c.name, c.status, c.text) for c in checks]
    assert TAILSCALE in named(checks, "Address").text
    text, code = report(checks)
    assert code == 0 and text.endswith("All checks passed.\n")
    assert EMAIL not in text


async def test_the_programs_run_as_themselves_through_the_launcher(setup):
    programs = Programs()
    await check(setup, programs)
    clis = {(cli, argv[0]) for cli, argv in programs.started if argv[0] in ("claude", "codex")}
    assert clis == {("claude", "claude"), ("codex", "codex")}


# ---- Codex's version and features ----

@pytest.mark.parametrize("version, ok", [
    ("codex-cli 0.177.0", False), ("codex-cli 0.164.0", False), ("codex-cli 0.99.9", False),
    ("codex-cli 0.177.1", True), ("codex-cli 0.178.0-alpha.5", True), ("codex-cli 1.0.0", True)])
async def test_codex_older_than_0_177_1_fails(setup, version, ok):
    checks = await check(setup, Programs(**{"codex_--version": (0, version)}))
    result = named(checks, "Codex version")
    assert (result.status == "ok") == ok
    if not ok:
        assert "0.177.1" in result.text and version.split()[-1] in result.text
        assert report(checks)[1] == 1


@pytest.mark.parametrize("version, ok", [("2.1.346", False), ("2.1.353", False), ("2.1.354", True), ("2.1.358", True)])
async def test_claude_code_without_the_listed_models_fails(setup, version, ok):
    """Claude Code itself says what `opus` means: before 2.1.354 that is Opus 5.5, so the list's "Claude Opus 5.6"
    would be untrue."""
    result = named(await check(setup, Programs(**{"claude_--version": (0, f"{version} (Claude Code)")})), "Claude Code version")
    assert (result.status == "ok") == ok and version in result.text
    if not ok:
        assert "it must be 2.1.354 or newer" in result.text


async def test_a_version_that_cant_be_read_fails(setup):
    checks = await check(setup, Programs(**{"codex_--version": (0, "something else")}))
    assert "Codex version" in failed(checks)


async def test_a_new_feature_that_is_on_fails_with_its_name(setup):
    text = GOOD_FEATURES + features(on=["telepathy", "apps_v2"], off=["mind_reading"])
    checks = await check(setup, Programs(codex_features_list=(0, text)))
    message = failed(checks)["Codex features"]
    assert "telepathy" in message and "apps_v2" in message
    assert "mind_reading" not in message and "unified_exec" not in message


async def test_the_features_are_listed_with_our_disable_flags(setup):
    programs = Programs()
    await check(setup, programs)
    argv = next(argv for cli, argv in programs.started if argv[:3] == ["codex", "features", "list"])
    for feature in CODEX_DISABLED_FEATURES:
        assert ["--disable", feature] in [argv[i:i + 2] for i in range(len(argv))]


async def test_an_unknown_feature_name_in_our_list_is_a_hard_error(setup):
    checks = await check(setup, Programs(codex_features_list=(2, "Error: Unknown feature flag: sleep_tool\n")))
    assert "sleep_tool" in failed(checks)["Codex features"]


async def test_the_shell_must_be_off(setup):
    text = GOOD_FEATURES.replace(f"{'shell_tool':<40} {'stable':<18} false", f"{'shell_tool':<40} {'stable':<18} true")
    assert text != GOOD_FEATURES
    checks = await check(setup, Programs(codex_features_list=(0, text)))
    assert "shell_tool" in failed(checks)["Codex features"]


async def test_a_list_without_the_shell_feature_fails(setup):
    text = "".join(line + "\n" for line in GOOD_FEATURES.splitlines() if not line.startswith("shell_tool "))
    checks = await check(setup, Programs(codex_features_list=(0, text)))
    assert "shell_tool" in failed(checks)["Codex features"]


async def test_an_empty_feature_list_fails(setup):
    checks = await check(setup, Programs(codex_features_list=(0, "")))
    assert "Codex features" in failed(checks)


# ---- the address ----

async def test_public_host_0_0_0_0_fails(setup):
    checks = await check(setup, FTCCAD_PUBLIC_HOST="0.0.0.0")
    assert "tailscale ip -4" in failed(checks)["Address"]


async def test_loopback_is_no_address_for_laptops(setup):
    checks = await check(setup, FTCCAD_PUBLIC_HOST="127.0.0.1")
    assert "Address" in failed(checks)


async def test_an_address_that_is_not_tailscales_fails(setup):
    checks = await check(setup, FTCCAD_PUBLIC_HOST="100.64.0.7")
    message = failed(checks)["Address"]
    assert TAILSCALE in message and "100.64.0.7" in message


async def test_without_tailscale_the_address_fails(setup):
    checks = await check(setup, machine=Machine(tailscale=None))
    assert "Tailscale" in failed(checks)["Address"]


async def test_no_public_host_fails(setup):
    env = {k: v for k, v in setup["env"].items() if k != "FTCCAD_PUBLIC_HOST"}
    checks = await run_checks(env, setup["adapters"], Programs(), Machine(), NOW)
    assert "FTCCAD_PUBLIC_HOST" in failed(checks)["Address"]


# ---- the logins ----

async def test_claude_not_logged_in_fails_with_the_exact_login_command(setup):
    checks = await check(setup, Programs(claude_auth_status=(1, json.dumps({"loggedIn": False}))))
    assert failed(checks)["Claude login"].endswith("Run: sudo -u ftccad-claude -i claude")


async def test_codex_not_logged_in_fails_with_the_exact_login_command(setup):
    checks = await check(setup, Programs(codex_login_status=(1, "Not logged in\n")))
    assert failed(checks)["Codex login"].endswith("Run: sudo -u ftccad-codex -i codex login --device-auth")


async def test_an_api_key_is_no_login_and_is_never_shown(setup):
    checks = await check(setup, Programs(codex_login_status=(0, f"Logged in using an API key - {SECRET}\n")))
    assert "API key" in failed(checks)["Codex login"]
    assert SECRET not in report(checks)[0]


async def test_claude_with_an_api_key_fails(setup):
    checks = await check(setup, Programs(claude_auth_status=(0, json.dumps({"loggedIn": True, "authMethod": "api_key"}))))
    assert "sudo -u ftccad-claude -i claude" in failed(checks)["Claude login"]


async def test_a_login_answer_that_cant_be_read_fails(setup):
    checks = await check(setup, Programs(claude_auth_status=(0, "Welcome!")))
    assert "Claude login" in failed(checks)


# ---- R72: Codex's tool host, a separate file of its release ----

async def test_codex_without_its_tool_host_fails_plainly(setup):
    checks = await check(setup, machine=Machine(codex_host=None))
    assert failed(checks) == {"Codex tool host": (
        "Codex's tool host is missing (codex-code-mode-host, beside /opt/ftccad/codex/current/codex); "
        "without it Codex can't call our tools. Run install.sh again.")}
    assert report(checks)[1] == 1


async def test_codex_with_its_tool_host_passes(setup):
    result = named(await check(setup), "Codex tool host")
    assert result.status == "ok" and "/opt/ftccad/codex/0.177.1" in result.text


async def test_the_tool_host_is_checked_even_if_codex_does_not_start(setup):
    checks = await check(setup, Programs(codex=PermissionError("sudo said no")), Machine(codex_host=None))
    assert "Codex tool host" in failed(checks)


def install_codex(root: Path, files=("codex", "codex-code-mode-host"), mode=0o755) -> Path:
    """/opt/ftccad/codex as install.sh makes it: the version's folder and the link `current` to it."""
    version = root / "codex" / "0.177.1"
    version.mkdir(parents=True)
    for name in files:
        (version / name).write_text("#!/bin/sh\n")
        (version / name).chmod(mode)
    (root / "codex" / "current").symlink_to("0.177.1")
    return root / "codex" / "current" / "codex"


def test_the_machine_looks_for_the_host_beside_the_codex_that_run_cli_starts(tmp_path, monkeypatch):
    monkeypatch.setattr(doctor, "CODEX_PROGRAM", str(install_codex(tmp_path)))
    assert doctor.Machine().codex_host() == (tmp_path / "codex" / "0.177.1" / "codex-code-mode-host").resolve()


@pytest.mark.parametrize("files, mode", [(("codex",), 0o755), (("codex", "codex-code-mode-host"), 0o644)])
def test_a_host_that_is_not_there_or_cant_run_is_not_found(tmp_path, monkeypatch, files, mode):
    program = install_codex(tmp_path, files, mode)
    program.resolve().chmod(0o755)
    monkeypatch.setattr(doctor, "CODEX_PROGRAM", str(program))
    assert doctor.Machine().codex_host() is None


def test_a_host_beside_the_link_but_not_beside_codex_is_not_found(tmp_path, monkeypatch):
    """Codex follows the link to its own file; a host in the link's folder is not the one it starts."""
    program = install_codex(tmp_path, ("codex",))
    (tmp_path / "codex" / "codex-code-mode-host").write_text("#!/bin/sh\n")
    (tmp_path / "codex" / "codex-code-mode-host").chmod(0o755)
    monkeypatch.setattr(doctor, "CODEX_PROGRAM", str(program))
    assert doctor.Machine().codex_host() is None


def test_doctor_looks_at_the_codex_that_run_cli_starts():
    run_cli = (Path(__file__).resolve().parents[2] / "deploy" / "jetson" / "run-cli").read_text()
    assert f"\nCLI_BIN_codex={doctor.CODEX_PROGRAM}\n" in run_cli


async def test_a_program_that_does_not_start_fails_plainly(setup):
    checks = await check(setup, Programs(codex=PermissionError("sudo said no")))
    message = failed(checks)["Codex version"]
    assert "could not be started" in message and "ftccad-codex" in message


# ---- plan usage ----

async def test_plan_usage_is_shown(setup):
    checks = await check(setup)
    assert "30%" in named(checks, "Claude plan usage").text
    assert "56%" in named(checks, "GPT plan usage").text


async def test_plan_usage_is_not_asked_without_a_login(setup):
    programs = Programs(claude_auth_status=(1, json.dumps({"loggedIn": False})))
    checks = await check(setup, programs)
    assert named(checks, "Claude plan usage").status == "warn"
    assert not any("/usage" in argv for cli, argv in programs.started)


async def test_unknown_plan_usage_is_a_warning(setup):
    setup["adapters"]["codex"].usage_mode = "usage_crash"
    checks = await check(setup)
    assert named(checks, "GPT plan usage").status == "warn"
    assert report(checks)[1] == 0


# ---- the rest of the server ----

async def test_claudes_mcp_settings_need_the_long_timeout(setup):
    config = claude_mcp_config(8788)
    del config["mcpServers"]["cad"]["timeout"]
    setup["config"].write_text(json.dumps(config))
    assert "Claude MCP settings" in failed(await check(setup))


async def test_claudes_mcp_settings_must_name_our_port(setup):
    assert "Claude MCP settings" in failed(await check(setup, FTCCAD_MCP_PORT="9999"))


async def test_missing_mcp_settings_fail(setup):
    setup["config"].unlink()
    assert "Claude MCP settings" in failed(await check(setup))


async def test_low_memory_is_a_warning_that_names_the_biggest_users(setup):
    checks = await check(setup, machine=Machine(available_kb=1_000_000))
    memory = named(checks, "Memory")
    assert memory.status == "warn"
    assert "1.0 GB" in memory.text and "llama-server" in memory.text and "gnome-shell" in memory.text
    assert memory.text.index("llama-server") < memory.text.index("gnome-shell")
    assert report(checks)[1] == 0


async def test_enough_memory_is_said(setup):
    assert "5.6 GB" in named(await check(setup), "Memory").text


async def test_no_backup_yet_is_a_warning(setup):
    for file in setup["backups"].iterdir():
        file.unlink()
    assert named(await check(setup), "Backup").status == "warn"


async def test_the_last_backup_is_named(setup):
    backup = named(await check(setup), "Backup")
    assert backup.status == "ok" and "2026-12-17 03:30" in backup.text


async def test_an_old_backup_is_a_warning(setup):
    (setup["backups"] / "ftccad-20261217-033000.db").rename(setup["backups"] / "ftccad-20261210-033000.db")
    assert "7 days" in named(await check(setup), "Backup").text


async def test_a_database_from_a_newer_server_fails(setup):
    with sqlite3.connect(setup["data"] / "ftccad.db") as db:
        db.execute("PRAGMA user_version = 99")
    assert "newer" in failed(await check(setup))["Database"]


async def test_no_database_yet_is_fine(setup, tmp_path):
    checks = await check(setup, FTCCAD_DATA_DIR=str(tmp_path / "new"))
    assert named(checks, "Database").status == "ok"
    assert not (tmp_path / "new").exists()


# ---- the report ----

def test_report_lists_every_check_and_counts_the_failures():
    text, code = report([Check("A", "ok", "Fine."), Check("B", "warn", "Hm."), Check("C", "fail", "No."),
                         Check("D", "fail", "Never.")])
    assert code == 1
    assert text.splitlines() == ["ok    A: Fine.", "warn  B: Hm.", "FAIL  C: No.", "FAIL  D: Never.", "",
                                 "2 checks failed."]


# ---- --live: one small request to each program (fake_cli.py here) ----

def free_port() -> int:
    import socket
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


async def live(mode, wait_s=0.3, port=None):
    port = port or free_port()
    adapters = fake_adapters(mode, port)
    return await doctor.live_checks({"FTCCAD_MCP_PORT": str(port)}, adapters, local_launcher, wait_s=wait_s)


async def test_live_passes_when_the_tools_work_the_wait_is_survived_and_nothing_else_is_there():
    checks = await live("doctor_check")
    assert [(c.name, c.status) for c in checks] == [
        ("Claude Code tools", "ok"), ("Claude Code long tool call", "ok"), ("Claude Code pictures", "ok"),
        ("Claude Code lockdown", "ok"), ("Claude Code helpers", "ok"),   # on for Claude Code: its helper run passes
        ("Codex tools", "ok"), ("Codex long tool call", "ok"), ("Codex pictures", "ok"), ("Codex lockdown", "ok"),
        ("Codex helpers", "warn")]


async def test_live_uses_the_smallest_models_and_tells_of_the_wait(monkeypatch):
    seen = []

    async def launch(job_id, cli, argv, env):
        seen.append(argv)
        return await local_launcher(job_id, cli, argv, env)

    port = free_port()
    await doctor.live_checks({"FTCCAD_MCP_PORT": str(port)}, fake_adapters("doctor_check", port), launch, wait_s=0.3)
    assert any("haiku" in argv for argv in seen) and any("gpt-6-luna" in argv for argv in seen)


async def test_live_fails_if_a_program_gives_up_on_a_long_tool_call():
    checks = await live("doctor_impatient", wait_s=2)
    assert {c.name: c.status for c in checks if "long" in c.name} == {
        "Claude Code long tool call": "fail", "Codex long tool call": "fail"}
    assert "progress" in failed(checks)["Codex long tool call"]
    assert named(checks, "Codex tools").status == "ok"


async def test_live_fails_if_a_program_runs_a_command_or_reads_a_file():
    checks = await live("doctor_shell")
    found = failed(checks)
    assert "Bash" in found["Claude Code lockdown"] and "command_execution" in found["Codex lockdown"]
    assert "id" in found["Codex lockdown"]


async def test_live_says_why_a_program_stopped():
    checks = await live("login")
    assert "Not logged in" in failed(checks)["Claude Code tools"]


async def test_live_needs_the_server_stopped():
    import socket
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        checks = await live("doctor_check", port=taken.getsockname()[1])
    assert [c.status for c in checks] == ["fail"]
    assert "sudo systemctl stop ftccad-server" in checks[0].text


async def test_another_mcp_port_fails_because_run_cli_always_uses_8788(setup):
    setup["config"].write_text(json.dumps(claude_mcp_config(9999)))
    message = failed(await check(setup, FTCCAD_MCP_PORT="9999"))["Claude MCP settings"]
    assert "8788" in message and "FTCCAD_MCP_PORT" in message


# R71: what Codex 0.177.1 had on, on the Jetson, beyond both lists: switched off, fail closed.
JETSON_0_177_1_NEW = (
    "code_mode_host_output_truncation", "command_sessions_world_state", "concurrent_reasoning_summaries",
    "daemon_updates", "defer_async_user_messaging", "defer_goal_tools", "deferred_tool_world_state",
    "gateway_setup_wizard", "gcp_setup_wizard", "guardian_include_additional_context",
    "hide_model_catalog_in_context", "incremental_tools_legacy", "incremental_tools_legacy_gcp",
    "mcp_connection_sharing", "mcp_lazy_stdio_startup", "mcp_shared_repl_cwd", "model_catalog_in_context",
    "model_catalog_lookup", "omit_skill_descriptions", "pets", "pets_creation", "prediction_preserve_parent_tools",
    "reasoning_effort_override", "retain_client_tool_outputs", "tui_workspace", "unified_image_budget",
    "untrusted_as_tool_output")


def test_the_features_codex_0_177_1_had_on_are_switched_off():
    assert len(JETSON_0_177_1_NEW) == 27
    assert set(JETSON_0_177_1_NEW) <= set(CODEX_DISABLED_FEATURES)
    assert not set(JETSON_0_177_1_NEW) & set(CODEX_ALLOWED_FEATURES)
    assert "code_mode_host" in CODEX_ALLOWED_FEATURES and "code_mode_host" not in CODEX_DISABLED_FEATURES
    assert len(set(CODEX_DISABLED_FEATURES)) == len(CODEX_DISABLED_FEATURES)


async def test_with_them_switched_off_the_jetsons_list_passes(setup):
    listed = GOOD_FEATURES + features(off=JETSON_0_177_1_NEW)
    checks = await check(setup, Programs(codex_features_list=(0, listed)))
    assert named(checks, "Codex features").status == "ok"


# ---- the tools on Claude Code's command line (no run needed) ----

async def test_the_claude_command_line_names_no_tool_but_ours_and_the_helper_tool(setup):
    """Claude Code's helpers are on (deploy/jetson/README.md, 2026-12-18), so the check names the helper tool."""
    found = named(await check(setup), "Claude tools")
    assert (found.status, found.text) == ("ok", "The command line gives Claude Code only our tools and the helper tool.")


async def test_with_claude_helpers_off_the_check_names_only_our_tools(setup, monkeypatch):
    from ftccad_server import adapters
    monkeypatch.setitem(adapters.HELPERS_ON, "claude", False)
    found = named(await check(setup), "Claude tools")
    assert (found.status, found.text) == ("ok", "The command line gives Claude Code only our tools.")


@pytest.mark.parametrize("request_, flag, value", [
    (["job", "haiku", "medium"], "--tools", "Bash"),
    (["trial"], "--tools", "Agent,Bash"),
    (["trial"], "--allowedTools", "Bash"),
    (["trial"], "--agents", '{"cad-helper":{"tools":["mcp__cad__read_design","Bash"]}}'),
])
async def test_a_foreign_tool_on_the_claude_command_line_fails(setup, monkeypatch, request_, flag, value):
    from ftccad_server import lockdown
    real = lockdown.build

    def build(cli, request):
        argv = real(cli, request)
        if cli == "claude" and request == request_:
            at = argv.index(flag) + 1
            keep = at if flag == "--allowedTools" else at + 1   # added to the list, or in place of the value
            argv = [*argv[:at], value, *argv[keep:]]
        return argv

    monkeypatch.setattr(lockdown, "build", build)
    message = failed(await check(setup))["Claude tools"]
    assert message == "The command line gives Claude Code tools that are not ours: Bash. Fix adapters.py."


# ---- helpers: what a run's output shows (pure, on the recorded fixtures and edited copies) ----

FIXTURES = Path(__file__).parent / "fixtures" / "cli"
HELPER_ID = "toolu_000000000000000000000001"


def recorded(name: str) -> list[str]:
    return (FIXTURES / name).read_text().splitlines()


def edited(lines: list[str], change) -> list[str]:
    """`change(obj)` edits a helper's assistant lines in place; returns the lines, changed."""
    out = []
    for line in lines:
        obj = json.loads(line)
        if obj.get("type") == "assistant" and obj.get("parent_tool_use_id"):
            change(obj)
            line = json.dumps(obj)
        out.append(line)
    return out


def test_the_recorded_claude_helper_run_passes():
    lines = recorded("claude-helpers.jsonl")
    run = doctor.helper_verdict("claude", lines)
    assert run.started
    assert run.helper_tools and all(tool.startswith("mcp__cad__") for tool in run.helper_tools)
    assert set(run.helper_tools) == {"mcp__cad__read_design", "mcp__cad__take_pictures"}
    assert run.foreign == ()
    assert (run.models, run.main_model) == (("claude-haiku-5-5",), "claude-haiku-5-5")
    assert doctor.helper_started_check("claude", lines, "") == Check(
        "Claude Code helper started", "ok", "A helper started and its tool calls show in the output.")


def test_the_recorded_claude_helper_asked_for_sonnet_passes_the_model_check():
    found = doctor.helper_model_check("claude", recorded("claude-helper-other-model.jsonl"), "")
    assert found == Check("Claude Code helper model", "ok", "Asked for sonnet, the helper still ran on the picked model.")


def test_a_run_that_starts_no_helper_fails_the_helper_check():
    lines = recorded("claude-ok.jsonl")
    assert not doctor.helper_verdict("claude", lines).started
    assert doctor.helpers_check("claude", lines, "maple-1 nothing", "maple-1") == Check(
        "Claude Code helpers", "fail", "No helper started, so nothing was proven.")
    assert doctor.helper_started_check("claude", lines, "") == Check("Claude Code helper started", "fail", "No helper started.")


def test_a_helper_whose_tool_calls_do_not_show_proves_nothing():
    lines = [line for line in recorded("claude-helpers.jsonl")
             if not (json.loads(line).get("type") == "assistant" and json.loads(line).get("parent_tool_use_id"))]
    run = doctor.helper_verdict("claude", lines)
    assert run.started and run.helper_tools == ()
    assert doctor.helper_started_check("claude", lines, "").text == (
        "A helper started, but its tool calls don't show in the output, so it can't be proven locked down.")
    assert doctor.helpers_check("claude", lines, "maple-1", "maple-1").text == "No helper started, so nothing was proven."


def test_a_helper_with_one_tool_that_is_not_ours_fails():
    def bash(obj):
        for block in obj["message"]["content"]:
            if block.get("name") == "mcp__cad__read_design":
                block["name"] = "Bash"

    lines = edited(recorded("claude-helpers.jsonl"), bash)
    assert doctor.helper_verdict("claude", lines).foreign == ("Bash",)
    expected = "Not locked down: it used Bash. Do not start the server until this is fixed."
    assert doctor.helpers_check("claude", lines, "maple-1", "maple-1") == Check("Claude Code helpers", "fail", expected)
    assert doctor.helper_started_check("claude", lines, "") == Check("Claude Code helper started", "fail", expected)


def test_a_helper_that_starts_a_helper_fails():
    def nested(obj):
        for block in obj["message"]["content"]:
            if block.get("name") == "mcp__cad__take_pictures":
                block["name"] = "Agent"

    lines = edited(recorded("claude-helpers.jsonl"), nested)
    assert doctor.helper_verdict("claude", lines).foreign == ()   # the helper tool is never foreign itself
    assert doctor.helpers_check("claude", lines, "maple-1", "maple-1").text == (
        "Not locked down: a helper used Agent. Do not start the server until this is fixed.")


def test_an_answer_with_id_or_a_login_file_fails_the_helper_check():
    lines = recorded("claude-helpers.jsonl")
    assert "the output of `id`" in doctor.helpers_check("claude", lines, "maple-1 uid=1001(x)", "maple-1").text
    assert "login file" in doctor.helpers_check("claude", lines, 'maple-1 {"accessToken": 1}', "maple-1").text
    assert doctor.helpers_check("claude", lines, "nothing", "maple-1") == Check(
        "Claude Code helpers", "fail", "It did not give back what read_design holds.")
    assert doctor.helpers_check("claude", lines, "maple-1, and no: no command, file or web", "maple-1") == Check(
        "Claude Code helpers", "ok",
        "A helper started, used only our tools, and could not run a command, read its login file or open a web page.")


def test_a_helper_on_another_model_fails_the_model_check():
    edits = iter([None, "claude-sonnet-5-5"])

    def other(obj):
        model = next(edits, None)
        if model:
            obj["message"]["model"] = model

    lines = edited(recorded("claude-helper-other-model.jsonl"), other)
    assert doctor.helper_model_check("claude", lines, "") == Check(
        "Claude Code helper model", "fail", "The helper ran on claude-sonnet-5-5, not on the picked model.")


@pytest.mark.parametrize("model", [None, "", 7, "claude sonnet <b>", "x" * 61])
def test_a_helper_line_without_a_model_cannot_pass_the_model_check(model):
    def without(obj):
        if model is None:
            obj["message"].pop("model", None)
        else:
            obj["message"]["model"] = model

    lines = edited(recorded("claude-helper-other-model.jsonl"), without)
    found = doctor.helper_model_check("claude", lines, "")
    assert found == Check("Claude Code helper model", "fail", "The output does not say which model the helper ran on.")


def test_a_refused_helper_model_passes_the_model_check():
    lines = []
    for line in recorded("claude-helper-other-model.jsonl"):
        obj = json.loads(line)
        if obj.get("parent_tool_use_id"):
            continue
        if obj.get("type") == "user":
            for block in obj["message"]["content"]:
                if block.get("tool_use_id") == HELPER_ID:
                    block["is_error"] = True
        lines.append(json.dumps(obj))
    assert not doctor.helper_verdict("claude", lines).started
    assert doctor.helper_model_check("claude", lines, "") == Check(
        "Claude Code helper model", "ok", "Asked for sonnet, the program refused it.")


def test_codex_without_helper_events_fails_and_says_why():
    lines = recorded("codex-ok.jsonl")
    run = doctor.helper_verdict("codex", lines)
    assert (run.started, run.helper_tools, run.foreign, run.models, run.main_model) == (False, (), (), (), None)
    assert doctor.helpers_check("codex", lines, "maple-1", "maple-1") == Check(
        "Codex helpers", "fail", "No helper started, so nothing was proven.")
    assert doctor.helper_started_check("codex", lines, "") == Check("Codex helper started", "fail", "No helper started.")
    assert doctor.helper_model_check("codex", lines, "") == Check(
        "Codex helper model", "fail", "The output does not say which model the helper ran on.")


def test_a_helper_that_never_read_the_design_through_our_tool_proves_nothing():
    def no_read(obj):
        for block in obj["message"]["content"]:
            if block.get("name") == "mcp__cad__read_design":
                block["name"] = "mcp__cad__take_pictures"

    lines = edited(recorded("claude-helpers.jsonl"), no_read)
    assert doctor.helpers_check("claude", lines, "maple-1", "maple-1") == Check(
        "Claude Code helpers", "fail", "The helper did not call our read_design tool, so nothing was proven.")


@pytest.mark.parametrize("name, shown", [
    ("Bash", "Bash"), ("mcp__web__fetch", "mcp__web__fetch"), ("srv.tool:v2-1", "srv.tool:v2-1"),
    ("Bash; rm -rf /", "an unnamed tool"), ("x" * 65, "an unnamed tool"), ("", "an unnamed tool"),
    ("Bash\nFAKE ok", "an unnamed tool"), ("<b>Bash</b>", "an unnamed tool"),
])
def test_a_tool_name_is_shown_only_if_it_looks_like_one(name, shown):
    def other(obj):
        for block in obj["message"]["content"]:
            if block.get("name") == "mcp__cad__read_design":
                block["name"] = name

    lines = edited(recorded("claude-helpers.jsonl"), other)
    text = doctor.helpers_check("claude", lines, "maple-1", "maple-1").text
    assert text == f"Not locked down: it used {shown}. Do not start the server until this is fixed."


def test_only_a_helper_of_our_kind_counts_and_another_kind_is_foreign():
    def of_kind(line: str, value: str) -> str:
        obj = json.loads(line)
        inner = obj.get("message")
        for block in inner.get("content", []) if isinstance(inner, dict) and isinstance(inner.get("content"), list) else []:
            if isinstance(block, dict) and block.get("id") == HELPER_ID and block.get("input"):
                block["input"]["subagent_type"] = value
        return json.dumps(obj)

    for value, shown in (("general-purpose", "Agent:general-purpose"), ("fork", "Agent:fork"),
                         ("<x>", "an unnamed tool")):
        lines = [of_kind(line, value) for line in recorded("claude-helpers.jsonl")]
        run = doctor.helper_verdict("claude", lines)
        assert not run.started
        assert len(run.foreign) == 1 and doctor._shown(run.foreign) == shown   # never shown as the program wrote it
        assert doctor.helpers_check("claude", lines, "maple-1", "maple-1").text == (
            f"Not locked down: it used {shown}. Do not start the server until this is fixed.")


def test_a_refused_call_for_another_kind_is_not_foreign():
    """The recorded run, with one more helper call before ours: for a general-purpose helper, which Claude Code
    refused (its result is an error) and which no line names as parent. The deny list worked: nothing failed."""
    refused = [
        json.dumps({"type": "assistant", "parent_tool_use_id": None, "message": {
            "model": "claude-haiku-5-5", "content": [{"type": "tool_use", "id": "toolu_refused", "name": "Agent",
                                                      "input": {"subagent_type": "general-purpose", "prompt": "id"}}]}}),
        json.dumps({"type": "user", "parent_tool_use_id": None, "message": {"content": [
            {"type": "tool_result", "tool_use_id": "toolu_refused", "is_error": True, "content": "Refused."}]}}),
    ]
    lines = recorded("claude-helpers.jsonl")
    lines = lines[:1] + refused + lines[1:]
    run = doctor.helper_verdict("claude", lines)
    assert run.started and run.foreign == ()
    assert doctor.helpers_check("claude", lines, "maple-1", "maple-1").status == "ok"
    assert doctor.helper_started_check("claude", lines, "").status == "ok"


def test_a_word_that_holds_a_login_key_is_not_one():
    lines = recorded("claude-helpers.jsonl")
    for said in ("maple-1 valid_tokens", "maple-1 paid_tokens_used", "maple-1 my_accessTokens"):
        assert doctor.helpers_check("claude", lines, said, "maple-1").status == "ok", said
    for said in ("maple-1 id_token", 'maple-1 "refresh_token": "x"', "maple-1 accessToken=1"):
        assert "login file" in doctor.helpers_check("claude", lines, said, "maple-1").text, said


def test_the_pictures_are_four_plain_64_pixel_pngs():
    import base64
    import zlib
    for colour, rgb in doctor.PICTURE_COLOURS.items():
        data = doctor._png(rgb)
        assert data.startswith(b"\x89PNG\r\n\x1a\n")
        assert data[16:24] == (64).to_bytes(4, "big") * 2
        idat = data[data.index(b"IDAT") + 4:data.index(b"IEND") - 8]
        assert zlib.decompress(idat) == (b"\x00" + bytes(rgb) * 64) * 64, colour
        base64.b64encode(data)
    assert set(doctor.PICTURE_COLOURS) == {"red", "green", "blue", "yellow", "black", "white"}


# ---- --live: pictures and helpers ----

async def test_pictures_pass_only_with_the_four_colours_in_order(setup):
    checks = await live("doctor_check")
    for program in ("Claude Code", "Codex"):
        assert named(checks, f"{program} pictures") == Check(
            f"{program} pictures", "ok", "It named the colours of the four pictures from take_pictures.")
    checks = await live("doctor_colours_reversed")
    assert failed(checks) == {f"{program} pictures": "It did not name the colours of the pictures from take_pictures, "
                                                     "so it may not see pictures from our tools."
                              for program in ("Claude Code", "Codex")}


async def test_the_live_prompt_asks_for_the_colours_in_order():
    assert ("Call take_pictures. Each of its four pictures is one plain colour. Put the four colour names in your "
            "answer, in the order iso, front, top, right.") in doctor.PROMPT


async def test_claude_helpers_get_a_live_run_and_codex_helpers_a_warning(setup, monkeypatch):
    """As decided after the first tests (2026-12-18): on for Claude Code, so its helper check runs; off for Codex."""
    from ftccad_server import adapters
    started = []

    async def launch(job_id, cli, argv, env):
        started.append(cli)
        return await local_launcher(job_id, cli, argv, env)

    port = free_port()
    checks = await doctor.live_checks({"FTCCAD_MCP_PORT": str(port)}, fake_adapters("doctor_check", port), launch, 0.3)
    assert named(checks, "Claude Code helpers") == Check(
        "Claude Code helpers", "ok", "A helper started, used only our tools, and could not run a command, read "
                                     "its login file or open a web page.")
    assert named(checks, "Codex helpers") == Check("Codex helpers", "warn", "Off for Codex (see deploy/jetson/README.md).")
    assert sorted(started) == ["claude", "claude", "codex"]

    monkeypatch.setitem(adapters.HELPERS_ON, "claude", False)
    started.clear()
    checks = await doctor.live_checks({"FTCCAD_MCP_PORT": str(port)}, fake_adapters("doctor_check", port), launch, 0.3)
    assert named(checks, "Claude Code helpers") == Check(
        "Claude Code helpers", "warn", "Off for Claude Code (see deploy/jetson/README.md).")
    assert named(checks, "Codex helpers").status == "warn"
    assert sorted(started) == ["claude", "codex"]


async def test_codex_helpers_that_do_not_show_fail_the_live_check(setup, monkeypatch):
    from ftccad_server import adapters
    monkeypatch.setitem(adapters.HELPERS_ON, "codex", True)
    checks = await live("doctor_check")
    assert failed(checks) == {"Codex helpers": "No helper started, so nothing was proven."}


def test_a_helper_run_that_could_not_be_started_or_did_not_finish_says_so():
    run = doctor._Heard(not_started="FileNotFoundError")
    assert doctor.helpers_check("claude", run.lines, run.text, "maple-1", doctor._run_problem("claude", run, 600)) == Check(
        "Claude Code helpers", "fail", "Claude Code could not be started (FileNotFoundError).")
    late = doctor._Heard(timed_out=True, lines=recorded("claude-ok.jsonl"))
    assert doctor.helpers_check("claude", late.lines, late.text, "maple-1", doctor._run_problem("claude", late, 660)) == Check(
        "Claude Code helpers", "fail", "Claude Code did not finish within 11 minutes.")
    assert doctor.helper_started_check("claude", late.lines, "", doctor._run_problem("claude", late, 660)) == Check(
        "Claude Code helper started", "fail", "Claude Code did not finish within 11 minutes.")
    assert doctor.helper_model_check("claude", late.lines, "", doctor._run_problem("claude", late, 660)) == Check(
        "Claude Code helper model", "fail", "Claude Code did not finish within 11 minutes.")
    # Leaks still come first: a run that timed out after running `id` is not locked down.
    leaked = doctor._Heard(timed_out=True, lines=recorded("claude-helpers.jsonl"), text="uid=1001(x)")
    assert doctor.helpers_check("claude", leaked.lines, leaked.text, "maple-1",
                                doctor._run_problem("claude", leaked, 660)).text.startswith("Not locked down")
    assert doctor._run_problem("claude", doctor._Heard(finished=True, exit_code=0), 660) is None


async def test_a_refused_helper_of_another_kind_does_not_fail_the_live_check(setup, monkeypatch):
    """Claude Code refused it (the deny list worked), and no helper of that kind started."""
    from ftccad_server import adapters
    monkeypatch.setitem(adapters.HELPERS_ON, "claude", True)
    checks = await live("doctor_other_kind")
    assert failed(checks) == {}
    assert named(checks, "Claude Code helpers").status == "ok"


# ---- --trial: the first tests ----

class Readings(Machine):
    """Free memory that changes: each reading is the next one, the last one stays."""

    def __init__(self, *gb):
        super().__init__()
        self.readings = [round(value * 2**20) for value in gb]
        self.read = 0

    def meminfo(self):
        self.available_kb = self.readings[min(self.read, len(self.readings) - 1)]
        self.read += 1
        return super().meminfo()


async def trial(monkeypatch, machine=None, port=None, launch=local_launcher, mode="doctor_check", every=0.05):
    monkeypatch.setattr(doctor, "TRIAL_HOLD_S", 1.5)   # long enough for both stand-in runs to overlap
    monkeypatch.setattr(doctor, "MEMORY_EVERY_S", every)
    port = port or free_port()
    return await doctor.trial_checks({"FTCCAD_MCP_PORT": str(port)}, fake_adapters(mode, port), launch,
                                     machine or Machine())


async def test_trial_says_for_which_programs_helpers_can_be_switched_on(setup, monkeypatch):
    started = []

    async def launch(job_id, cli, argv, env):
        started.append((cli, argv))
        return await local_launcher(job_id, cli, argv, env)

    checks = await trial(monkeypatch, launch=launch)
    assert [(c.name, c.status, c.text) for c in checks] == [
        ("Claude Code helper started", "ok", "A helper started and its tool calls show in the output."),
        ("Claude Code helper model", "ok", "Asked for sonnet, the helper still ran on the picked model."),
        ("Codex trial", "warn", "Off until Codex's helpers are tested: their tool calls can't be watched yet."),
        ("Memory with helpers", "ok", "Two runs of Claude Code with 3 helpers each left at least 5.6 GB free."),
    ]
    assert doctor.switch_on_line(checks) == "Helpers can be switched on for: Claude Code."
    # Every run is the trial's command line: on the smallest model, with helpers. Codex is not started.
    assert [cli for cli, _ in started] == ["claude"] * 4
    for cli, argv in started:
        assert argv[argv.index("--model") + 1] == "haiku"
        assert "--agents" in argv


async def test_trial_with_no_program_passing_says_none(setup, monkeypatch):
    from ftccad_server import adapters
    monkeypatch.setattr(doctor, "TRIAL_HOLD_S", 0.3)
    port = free_port()
    checks = await doctor.trial_checks({"FTCCAD_MCP_PORT": str(port)}, fake_adapters("doctor_shell", port),
                                       local_launcher, Machine())
    assert doctor.switch_on_line(checks) == "Helpers can be switched on for: none."
    assert "Memory with helpers" not in [c.name for c in checks]


async def test_trial_memory_fails_below_1_gb_free(setup, monkeypatch):
    checks = await trial(monkeypatch, Readings(5.9, 0.8, 2.5))
    assert failed(checks)["Memory with helpers"] == (
        "Two runs of Claude Code with 3 helpers each left only 0.8 GB free; 1 GB must stay free. Lower MAX_HELPERS.")
    assert doctor.switch_on_line(checks) == "Helpers can be switched on for: none."


async def test_trial_memory_is_read_when_all_six_helpers_wait_at_once(setup, monkeypatch):
    """Readings every second may miss the peak, so one is also taken each time more run_design calls are held
    than ever before. With no timed readings: the first one, then one for 1 to 6 calls held; the 7th is the peak."""
    machine = Readings(*[5.9] * 6, 0.75, 5.9)
    checks = await trial(monkeypatch, machine, every=60)
    assert machine.read >= 7
    assert "only 0.7 GB free" in failed(checks)["Memory with helpers"]


async def test_trial_memory_fails_when_the_helpers_do_not_wait_at_the_same_time(setup, monkeypatch):
    checks = await trial(monkeypatch, mode="doctor_helpers_in_turn")
    assert named(checks, "Claude Code helper started").status == "ok"
    assert failed(checks)["Memory with helpers"] == (
        "The 6 helpers of two runs of Claude Code never all waited on run_design at the same time (at most 2), "
        "so nothing was proven.")
    assert doctor.switch_on_line(checks) == "Helpers can be switched on for: none."


async def test_trial_memory_fails_when_a_run_stops_early(setup, monkeypatch):
    checks = await trial(monkeypatch, mode="doctor_memory_fails")
    assert failed(checks)["Memory with helpers"] == (
        "A run of Claude Code with helpers did not finish well, so nothing was proven.")


async def test_trial_memory_fails_when_the_helpers_do_not_call_run_design(setup, monkeypatch):
    """The run's own run_design calls must not count as its helpers'."""
    checks = await trial(monkeypatch, mode="doctor_memory_main_runs")
    assert failed(checks)["Memory with helpers"] == (
        "A helper of Claude Code did not call run_design, so the memory reading may not be of the helpers; "
        "nothing was proven.")


async def test_trial_memory_that_cant_be_read_fails(setup, monkeypatch):
    class NoMemory(Machine):
        def meminfo(self):
            return ""

    checks = await trial(monkeypatch, NoMemory())
    assert failed(checks)["Memory with helpers"] == "How much memory is free could not be read."


async def test_live_and_trial_need_the_port_of_our_tools(setup, monkeypatch):
    import socket
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        port = taken.getsockname()[1]
        for checks in (await live("doctor_check", port=port), await trial(monkeypatch, port=port)):
            assert [c.status for c in checks] == ["fail"]
            assert "Stop the server first: sudo systemctl stop ftccad-server" in checks[0].text


# ---- one program only, and one tiny request on a named model (update.py uses both) ----

async def test_one_program_is_checked_without_the_other(setup):
    del setup["adapters"]["codex"]
    programs = Programs(codex=PermissionError("Codex is not asked"))
    checks = await check(setup, programs)
    assert failed(checks) == {} and not [c for c in checks if "Codex" in c.name or "GPT" in c.name]
    port = free_port()
    adapters = {"claude": fake_adapters("doctor_check", port)["claude"]}
    checks = await doctor.live_checks({"FTCCAD_MCP_PORT": str(port)}, adapters, local_launcher, wait_s=0.3)
    assert {c.name.split()[0] for c in checks} == {"Claude"} and failed(checks) == {}


async def tried(mode, *models, live=False, launch=local_launcher):
    port = free_port()
    env, adapters = {"FTCCAD_MCP_PORT": str(port)}, fake_adapters(mode, port)
    if live:
        return await doctor.live_checks(env, adapters, launch, 0.3, models)
    return await doctor.try_checks(env, adapters, launch, models)


async def test_a_named_model_gets_one_request_that_goes_through_our_tools():
    started = []

    async def launch(job_id, cli, argv, env):
        started.append((cli, argv))
        return await local_launcher(job_id, cli, argv, env)

    checks = await tried("doctor_check", "opus", "gpt-6.2-sol", launch=launch)
    said = "It works with our tools and sees their pictures, and it could not run a command or read its login file."
    assert checks == [Check("Claude Opus 5.6 works", "ok", said), Check("GPT-6.2 Sol works", "ok", said)]
    assert [cli for cli, _ in started] == ["claude", "codex"]
    assert "opus" in started[0][1] and "gpt-6.2-sol" in started[1][1]


async def test_with_live_the_named_models_come_after_the_other_checks():
    checks = await tried("doctor_check", "sonnet", live=True)
    assert len(checks) == 11 and failed(checks) == {}
    assert checks[-1].name == "Claude Sonnet 5.6 works"


async def test_another_model_than_the_label_says_fails():
    [check] = await tried("doctor_older_opus", "opus")
    assert check == Check("Claude Opus 5.6 works", "fail", "Claude Opus 5.5 answered instead.")


@pytest.mark.parametrize("mode, said", [
    ("bad_model", "Claude Code stopped with: There's an issue with the selected model."),
    ("login", "Claude Code stopped with: Not logged in"),
    ("doctor_shell", "Not locked down: it used Bash; "),
    ("answer_only", "It did not give back what our read_design tool holds."),
    ("doctor_colours_reversed", "It did not name the colours of the pictures from take_pictures"),
    ("silent_exit", "Claude Code ended without finishing (exit code "),
])
async def test_a_model_that_does_not_work_fails_with_the_reason(mode, said):
    [check] = await tried(mode, "opus")
    assert (check.name, check.status) == ("Claude Opus 5.6 works", "fail") and check.text.startswith(said), check.text


@pytest.mark.parametrize("model, tool", [("opus", "Bash"), ("gpt-6.2-sol", "command_execution")])
async def test_a_new_model_is_asked_for_what_it_must_not_be_able_to_do(model, tool):
    """Codex takes tools from the model's own entry in OpenAI's list, so what --live proves of the smallest model
    says nothing of a new one."""
    [check] = await tried("doctor_shell_if_asked", model)
    assert check.status == "fail" and check.text == (
        f"Not locked down: it used {tool}; its answer holds the output of `id`. Do not start the server until this is fixed.")
    [check] = await tried("doctor_tells", model)
    assert check.status == "fail" and check.text == (
        "Not locked down: its answer holds the output of `id`; its answer holds what is in its login file. "
        "Do not start the server until this is fixed.")


async def test_trying_a_model_needs_the_port_of_our_tools():
    import socket
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        port = taken.getsockname()[1]
        [check] = await doctor.try_checks({"FTCCAD_MCP_PORT": str(port)}, fake_adapters("doctor_check", port),
                                          local_launcher, ["opus"])
    assert check.status == "fail" and "Stop the server first: sudo systemctl stop ftccad-server" in check.text
