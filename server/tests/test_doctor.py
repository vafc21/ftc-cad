"""`ftccad-server doctor`: the checks of an installed server. The AI programs and the computer are stubs."""
import json
import os
import sqlite3
import sys
from datetime import UTC, datetime, timedelta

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
    ("claude", "--version"): (0, "2.1.346 (Claude Code)\n"),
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
    def __init__(self, tailscale=TAILSCALE + "\n", available_kb=5_900_000, ps=None):
        self.tailscale, self.available_kb = tailscale, available_kb
        self.ps = ps or " 120000 python3\n 4900000 llama-server\n 300000 gnome-shell\n 2000 bash\n"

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


async def test_claude_code_older_than_the_tested_version_fails(setup):
    checks = await check(setup, Programs(**{"claude_--version": (0, "2.1.300 (Claude Code)")}))
    assert "2.1.346" in failed(checks)["Claude Code version"]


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
        ("Claude Code tools", "ok"), ("Claude Code long tool call", "ok"), ("Claude Code lockdown", "ok"),
        ("Codex tools", "ok"), ("Codex long tool call", "ok"), ("Codex lockdown", "ok")]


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
    found = named(await check(setup), "Claude tools")
    assert found.status == "ok"
    assert found.text == "The command line gives Claude Code only our tools."


async def test_with_claude_helpers_on_the_check_names_the_helper_tool(setup, monkeypatch):
    from ftccad_server import adapters
    monkeypatch.setitem(adapters.HELPERS_ON, "claude", True)
    found = named(await check(setup), "Claude tools")
    assert (found.status, found.text) == ("ok", "The command line gives Claude Code only our tools and the helper tool.")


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
