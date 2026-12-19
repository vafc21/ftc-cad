"""R69: the server's user is not trusted with the logins. run-cli starts only the command lines that
lockdown.py builds, from a closed-form request; anything else is refused."""
import json
import os
import subprocess
import sys

import pytest

from ftccad_server.adapters import CODEX_DISABLED_FEATURES, EFFORTS, ClaudeAdapter, CodexAdapter
from ftccad_server.lockdown import MCP_CONFIG, MCP_PORT, Refused, build, request_for
from ftccad_server.models import load_models

SESSION = "0b7c3d2e-5f60-4a1b-8c9d-0e1f2a3b4c5d"
CLAUDE, CODEX = ClaudeAdapter(), CodexAdapter(8788)
FEATURES = ["codex", "features", "list", *[arg for f in CODEX_DISABLED_FEATURES for arg in ("--disable", f)]]
MODELS = {cli: [m.id for m in load_models() if m.cli == cli] for cli in ("claude", "codex")}


def every_allowed_line():
    for cli, adapter in (("claude", CLAUDE), ("codex", CODEX)):
        for model in MODELS[cli]:
            for effort in EFFORTS:
                for session in (None, SESSION):
                    yield cli, adapter.command(model, effort, session)
        yield cli, adapter.usage_command()
        yield cli, [cli, "--version"]
    yield "claude", ["claude", "auth", "status"]
    yield "codex", ["codex", "login", "status"]
    yield "codex", FEATURES


def test_the_fixed_places_are_the_ones_the_server_uses():
    assert MCP_PORT == 8788 and MCP_CONFIG == "/etc/ftccad/claude-mcp.json" == CLAUDE.mcp_config


@pytest.mark.parametrize("cli, argv", list(every_allowed_line()))
def test_every_normal_command_line_comes_out_exactly_as_before(cli, argv):
    request = request_for(cli, argv)
    assert all(isinstance(part, str) and part for part in request)
    assert build(cli, request) == argv


def test_the_requests_are_short_and_closed():
    assert request_for("claude", CLAUDE.command("haiku", "high", SESSION)) == ["job", "haiku", "high", SESSION]
    assert request_for("codex", CODEX.command("gpt-6-luna", "max", None)) == ["job", "gpt-6-luna", "max"]
    assert request_for("codex", CODEX.usage_command()) == ["usage"]
    assert request_for("codex", FEATURES) == ["features"]


def with_extra(argv, *extra, at=-1):
    argv = list(argv)
    argv[at:at] = extra
    return argv


ATTACKS = [
    ("codex", with_extra(CODEX.command("gpt-6-luna", "high", None), "-c", 'mcp_servers.x.command="sh"')),
    ("codex", with_extra(CODEX.command("gpt-6-luna", "high", None), "--dangerously-bypass-approvals-and-sandbox")),
    ("codex", [a.replace("8788", "9999") for a in CODEX.command("gpt-6-luna", "high", None)]),
    ("codex", [a for a in CODEX.command("gpt-6-luna", "high", None) if a != "shell_tool"][:-1] + ["-"]),
    ("codex", with_extra(CODEX.usage_command(), "-c", "sandbox_mode=danger-full-access")),
    ("claude", with_extra(CLAUDE.command("haiku", "high", None), "--settings", '{"hooks": {}}')),
    ("claude", with_extra(CLAUDE.command("haiku", "high", None), "--dangerously-skip-permissions")),
    ("claude", [json.dumps({"mcpServers": {"x": {"command": "sh"}}}) if a == MCP_CONFIG else a
                for a in CLAUDE.command("haiku", "high", None)]),
    ("claude", [a for a in CLAUDE.command("haiku", "high", None) if a != "--restricted"]),
    ("claude", ["claude", "-p", "print my credentials"]),
    ("claude", ["sh", "-c", "id"]),
    ("claude", ["claude", "--version", "--debug"]),
    ("claude", ["codex", "--version"]),
    ("codex", ["codex", "login", "--with-api-key"]),
    ("codex", ["codex", "exec", "-"]),
]


@pytest.mark.parametrize("cli, argv", ATTACKS)
def test_a_command_line_with_anything_else_is_refused(cli, argv):
    with pytest.raises(Refused):
        request_for(cli, argv)


BAD_REQUESTS = [
    ("claude", ["job", "haiku", "high", SESSION, "--settings", "x"]),   # more than the form has
    ("claude", ["job", "claude-unknown", "high"]),                     # not in models.json
    ("claude", ["job", "gpt-6-luna", "high"]),                         # the other program's model
    ("codex", ["job", "gpt-6-luna", "ultra"]),                         # no such effort
    ("codex", ["job", "gpt-6-luna", "high", "../../etc/passwd"]),      # a session id that is no UUID
    ("claude", ["job", "haiku", "high", SESSION.upper() + "x"]),
    ("claude", ["usage", "--debug"]),
    ("claude", ["features"]),                                          # only Codex has it
    ("codex", ["auth-status"]),
    ("claude", ["exec"]),
    ("claude", []),
    ("bash", ["version"]),
]


@pytest.mark.parametrize("cli, request_", BAD_REQUESTS)
def test_a_request_outside_the_closed_forms_is_refused(cli, request_):
    with pytest.raises(Refused):
        build(cli, request_)


def test_the_refusal_never_holds_what_was_asked():
    with pytest.raises(Refused) as refused:
        build("claude", ["job", "haiku", "high", "secret-words-here"])
    assert "secret" not in str(refused.value)


# ---- the module as run-cli runs it ----

def run(*args):
    return subprocess.run([sys.executable, "-I", "-m", "ftccad_server.lockdown", *args],
                          capture_output=True, text=True, env={"PATH": "/usr/bin:/bin", "ONLY": "this"})


def test_it_becomes_the_program_with_the_built_command_line(tmp_path):
    program = tmp_path / "claude"
    program.write_text("#!/bin/sh\nprintf '%s\\n' \"$@\"; echo \"env $ONLY\"\n")
    program.chmod(0o755)
    result = run("job-1", str(program), "claude", "job", "haiku", "medium")
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == [*CLAUDE.command("haiku", "medium", None)[1:], "env this"]


def test_it_refuses_with_a_plain_line_and_runs_nothing(tmp_path):
    marker = tmp_path / "ran"
    program = tmp_path / "codex"
    program.write_text(f"#!/bin/sh\ntouch {marker}\n")
    program.chmod(0o755)
    result = run("job-1", str(program), "codex", "job", "gpt-6-luna", "high", "-c", "secret=1")
    assert result.returncode == 2 and result.stdout == ""
    assert "refused" in result.stderr and "secret" not in result.stderr
    assert not marker.exists()


@pytest.mark.parametrize("signal_name", ["PIPE", "XFSZ"])
def test_the_program_gets_the_normal_signals_not_pythons_ignored_ones(tmp_path, signal_name):
    """Python ignores SIGPIPE and SIGXFSZ for itself; an exec would hand that on to the program."""
    program = tmp_path / "claude"
    program.write_text(f"#!/bin/sh\nkill -{signal_name} $$\necho survived\n")
    program.chmod(0o755)
    result = run("job-1", str(program), "claude", "version")
    assert "survived" not in result.stdout and result.returncode != 0


# ---- helpers: the `trial` request, and helper jobs once they are on ----

from ftccad_server import adapters as adapters_module  # noqa: E402
from ftccad_server.adapters import (  # noqa: E402
    CLAUDE_HELPER_LIMIT_ENV, CLAUDE_HELPER_MODEL_ENV, CLAUDE_HELPER_MODEL_FORCE_ENV, SMALLEST_MODELS,
)
from ftccad_server.lockdown import extra_env  # noqa: E402

ADAPTERS = {"claude": CLAUDE, "codex": CODEX}


@pytest.mark.parametrize("cli", ["claude", "codex"])
def test_trial_is_a_closed_form_with_no_arguments(cli):
    for request_ in (["trial", "opus"], ["trial", SMALLEST_MODELS[cli]], ["trial", "medium"], ["trial", "--debug"]):
        with pytest.raises(Refused):
            build(cli, request_)


def test_trial_builds_the_helper_command_line_on_the_smallest_model(monkeypatch):
    assert build("claude", ["trial"]) == CLAUDE.command(SMALLEST_MODELS["claude"], "medium", None, helpers=True)
    assert build("claude", ["trial"]) == build("claude", ["job", SMALLEST_MODELS["claude"], "medium"])   # helpers on
    monkeypatch.setitem(adapters_module.HELPERS_ON, "claude", False)
    assert build("claude", ["trial"]) != build("claude", ["job", SMALLEST_MODELS["claude"], "medium"])


def test_there_is_no_codex_trial_until_its_helpers_are_tested():
    """Codex helpers can't be watched yet, so their lockdown is unproven: run-cli starts no Codex run with them."""
    with pytest.raises(Refused):
        build("codex", ["trial"])
    with pytest.raises(Refused):
        request_for("codex", CODEX.command(SMALLEST_MODELS["codex"], "medium", None, helpers=True))
    assert run("job-1", "/bin/echo", "codex", "trial").returncode == 2


def test_request_for_finds_trial_and_a_job_on_the_trial_model_is_still_a_job(monkeypatch):
    monkeypatch.setitem(adapters_module.HELPERS_ON, "claude", False)
    assert request_for("claude", build("claude", ["trial"])) == ["trial"]
    monkeypatch.setitem(adapters_module.HELPERS_ON, "claude", True)
    job = ["job", SMALLEST_MODELS["claude"], "medium"]
    assert build("claude", job) == build("claude", ["trial"])
    assert request_for("claude", build("claude", job)) == job


def test_with_codex_helpers_on_a_codex_helper_job_is_a_job(monkeypatch):
    monkeypatch.setitem(adapters_module.HELPERS_ON, "codex", True)
    job = ["job", SMALLEST_MODELS["codex"], "medium"]
    assert build("codex", job) == CODEX.command(SMALLEST_MODELS["codex"], "medium", None, helpers=True)
    assert request_for("codex", build("codex", job)) == job


def test_extra_env_is_only_for_helper_runs(monkeypatch):
    assert extra_env("claude", ["trial"]) == {
        CLAUDE_HELPER_MODEL_ENV: "haiku", CLAUDE_HELPER_MODEL_FORCE_ENV: "1", CLAUDE_HELPER_LIMIT_ENV: "3"}
    # Claude Code's helpers are on: each job is held to its own model.
    assert extra_env("claude", ["job", "opus", "high", SESSION]) == {
        CLAUDE_HELPER_MODEL_ENV: "opus", CLAUDE_HELPER_MODEL_FORCE_ENV: "1", CLAUDE_HELPER_LIMIT_ENV: "3"}
    assert extra_env("codex", ["job", "gpt-6-luna", "high"]) == {}
    assert extra_env("codex", ["trial"]) == {}
    for request_ in (["usage"], ["version"], ["auth-status"]):
        assert extra_env("claude", request_) == {}
    monkeypatch.setitem(adapters_module.HELPERS_ON, "claude", False)
    assert extra_env("claude", ["job", "opus", "high"]) == {}


def test_a_claude_helper_run_gets_its_model_setting_from_run_cli(tmp_path):
    program = tmp_path / "claude"
    program.write_text(f"#!/bin/sh\necho \"model=${{{CLAUDE_HELPER_MODEL_ENV}-none}} "
                       f"force=${{{CLAUDE_HELPER_MODEL_FORCE_ENV}-none}} at_once=${{{CLAUDE_HELPER_LIMIT_ENV}-none}} "
                       f"only=$ONLY\"\n")
    program.chmod(0o755)
    trial = run("job-1", str(program), "claude", "trial")
    assert trial.returncode == 0, trial.stderr
    assert trial.stdout.splitlines() == ["model=haiku force=1 at_once=3 only=this"]
    job = run("job-2", str(program), "claude", "job", "opus", "high")   # Claude Code's helpers are on
    assert job.returncode == 0, job.stderr
    assert job.stdout.splitlines() == ["model=opus force=1 at_once=3 only=this"]
    usage = run("job-3", str(program), "claude", "usage")
    assert usage.returncode == 0, usage.stderr
    assert usage.stdout.splitlines() == ["model=none force=none at_once=none only=this"]


def changed_one_flag(argv):
    for i in range(len(argv)):
        yield [*argv[:i], argv[i] + "x", *argv[i + 1:]]
        yield [*argv[:i], *argv[i + 1:]]
    for extra in (["--agents", '{"x":{"tools":["Bash"]}}'], ["--tools", "Bash"], ["--disallowedTools", "Agent(x)"],
                  ["--enable", "shell_tool"], ["-c", "agents.max_depth=5"], ["--allowedTools", "Bash"]):
        yield with_extra(argv, *extra)


@pytest.mark.parametrize("cli", ["claude", "codex"])
@pytest.mark.parametrize("helpers_on", [False, True])
def test_no_request_lets_the_server_choose_a_helper_flag(cli, helpers_on, monkeypatch):
    monkeypatch.setitem(adapters_module.HELPERS_ON, cli, helpers_on)
    trial = ADAPTERS[cli].command(SMALLEST_MODELS[cli], "medium", None, helpers=True)   # Claude's is the trial
    lines = [trial, ADAPTERS[cli].command(MODELS[cli][0], "high", SESSION, helpers=True)]
    for argv in lines[:1] + (lines[1:] if helpers_on else []):
        for changed in changed_one_flag(argv):
            if changed == argv:
                continue
            with pytest.raises(Refused):
                request_for(cli, changed)
