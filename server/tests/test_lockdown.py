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
