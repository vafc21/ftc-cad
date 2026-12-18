"""The only command lines that run-cli starts for the server (ruling R69).

The server's user (`ftccad`) is not trusted with the AI programs' logins. So it does not hand run-cli a
command line, only a request in a closed form, and run-cli (through `python -I -m ftccad_server.lockdown`,
from the root-owned venv) builds the command line here, with the same adapters the server uses:

    job MODEL EFFORT [SESSION_ID]     the message comes on stdin
    usage | version                   both programs
    auth-status                       Claude Code
    login-status | features           Codex

MODEL must be one of that program's models in models.json, EFFORT one of EFFORTS, SESSION_ID a UUID.
Our tools are always at 127.0.0.1:MCP_PORT. Anything else is refused, and the refusal never repeats
what was asked.
"""
from __future__ import annotations

import os
import signal
import sys

from .adapters import _CODEX_DISABLE, ClaudeAdapter, CodexAdapter

MCP_PORT = 8788
MCP_CONFIG = "/etc/ftccad/claude-mcp.json"
CLIS = ("claude", "codex")


class Refused(Exception):
    def __init__(self):
        super().__init__("not one of the allowed command lines")


def _fixed(cli: str) -> dict[str, list[str]]:
    adapter = _adapter(cli)
    lines = {"usage": adapter.usage_command(), "version": [cli, "--version"]}
    if cli == "claude":
        lines["auth-status"] = ["claude", "auth", "status"]
    else:
        lines["login-status"] = ["codex", "login", "status"]
        lines["features"] = ["codex", "features", "list", *_CODEX_DISABLE]
    return lines


def _adapter(cli: str) -> ClaudeAdapter | CodexAdapter:
    return ClaudeAdapter(MCP_CONFIG) if cli == "claude" else CodexAdapter(MCP_PORT)


def build(cli: str, request: list[str]) -> list[str]:
    """The command line for a request. Raises Refused."""
    if cli not in CLIS or not request:
        raise Refused
    mode, *args = request
    if mode == "job" and len(args) in (2, 3):
        model, effort, *session = args
        try:
            return _adapter(cli).command(model, effort, session[0] if session else None)
        except ValueError:   # a model, effort or session id the adapter does not take
            raise Refused from None
    lines = _fixed(cli)
    if args or mode not in lines:
        raise Refused
    return lines[mode]


def _after(argv: list[str], flag: str) -> str | None:
    return argv[argv.index(flag) + 1] if flag in argv[:-1] else None


def _job_request(cli: str, argv: list[str]) -> list[str] | None:
    if cli == "claude":
        model, effort, session = _after(argv, "--model"), _after(argv, "--effort"), _after(argv, "--resume")
    else:
        model = _after(argv, "-m")
        effort = next((arg.removeprefix("model_reasoning_effort=") for arg in argv
                       if arg.startswith("model_reasoning_effort=")), None)
        session = argv[3] if argv[1:3] == ["exec", "resume"] and len(argv) > 3 else None
    if model is None or effort is None:
        return None
    return ["job", model, effort] + ([session] if session is not None else [])


def request_for(cli: str, argv: list[str]) -> list[str]:
    """The request whose command line is exactly `argv`. Raises Refused for any other command line,
    so the server can't ask for more than run-cli would build."""
    if cli not in CLIS:
        raise Refused
    candidates = [[mode] for mode in _fixed(cli)]
    if (job := _job_request(cli, argv)) is not None:
        candidates.append(job)
    for request in candidates:
        try:
            if build(cli, request) == argv:
                return request
        except Refused:
            pass
    raise Refused


def main(args: list[str]) -> int:
    """run-cli's last step: `JOB_ID PROGRAM_FILE CLI REQUEST...` becomes the program, or refuses.
    `--check JOB_ID CLI REQUEST...` only says, by its exit code, whether the request would be refused."""
    check = args[:1] == ["--check"]
    if check:
        args = [*args[1:2], "", *args[2:]]
    if len(args) < 3:
        print("run-cli: refused: no request", file=sys.stderr)
        return 2
    job, program, cli, *request = args
    try:
        argv = build(cli, request)
    except Refused:
        said = f"refused a command line for job {job}: it is not one of the allowed forms"
        print(f"run-cli: {said}", file=sys.stderr)
        try:
            import syslog
            syslog.openlog("ftccad-run-cli")
            syslog.syslog(syslog.LOG_WARNING, said)
        except (ImportError, OSError):
            pass
        return 2
    if check:
        return 0
    for ignored_by_python in (signal.SIGPIPE, signal.SIGXFSZ):   # an exec would hand on Python's own choice
        signal.signal(ignored_by_python, signal.SIG_DFL)
    os.execv(program, [cli, *argv[1:]])
    return 0   # never reached


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
