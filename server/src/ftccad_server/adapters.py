"""Command lines, environments and output parsing for the Claude and Codex CLIs.

Adapters are stateless: one object serves many jobs at once and `parse` sees one
output line at a time. No process is started here (that is the job runner's task).
"""
from __future__ import annotations

import json
import os
import re
import uuid
from dataclasses import dataclass
from typing import Literal, Protocol

from .models import load_models

MESSAGE_HEADER = "Message from the student:"
EFFORTS = ("medium", "high", "max")
MCP_TIMEOUT_MS = "2000000"

# Codex features switched off so the AI gets our CAD tools and nothing else.
# `shell_tool` is what removes the shell: `unified_exec` stays on even when listed
# (seen with `codex features list` on 0.164.0, 0.176.0-alpha.10, 0.178.0-alpha.5).
# `code_mode_host` must stay ON: without it no tool works at all.
CODEX_DISABLED_FEATURES = (
    "shell_tool", "unified_exec", "unified_exec_tty", "shell_snapshot",
    "browser_use", "browser_use_external", "browser_use_full_cdp_access",
    "in_app_browser", "computer_use", "apps", "plugins", "remote_plugin",
    "plugin_sharing", "image_generation", "multi_agent", "goals", "tool_suggest",
    "skill_search", "skill_mcp_dependency_install", "hooks", "sleep_tool",
    "view_image", "workspace_dependencies", "in_app_local_automation",
    # On in Codex 0.177.1 on the Jetson and in neither list (ruling R71, fail closed: our tools need none).
    "code_mode_host_output_truncation", "command_sessions_world_state", "concurrent_reasoning_summaries",
    "daemon_updates", "defer_async_user_messaging", "defer_goal_tools", "deferred_tool_world_state",
    "gateway_setup_wizard", "gcp_setup_wizard", "guardian_include_additional_context",
    "hide_model_catalog_in_context", "incremental_tools_legacy", "incremental_tools_legacy_gcp",
    "mcp_connection_sharing", "mcp_lazy_stdio_startup", "mcp_shared_repl_cwd", "model_catalog_in_context",
    "model_catalog_lookup", "omit_skill_descriptions", "pets", "pets_creation", "prediction_preserve_parent_tools",
    "reasoning_effort_override", "retain_client_tool_outputs", "tui_workspace", "unified_image_budget",
    "untrusted_as_tool_output",
)
_CODEX_DISABLE = [arg for feature in CODEX_DISABLED_FEATURES for arg in ("--disable", feature)]

# The Codex features that were on with the list above in Codex 0.164.0 on Vlad's Mac. This is NOT a
# checked list: nobody has decided yet that each of them is harmless (some, such as code_mode_host,
# worktrees, daemon_auto_start, in_app_updates and write_stdin_approval, need a look). The names are
# decided with Vlad on the Jetson's own Codex version (plan step 6; its list goes in
# deploy/jetson/README.md). `ftccad-server doctor` fails for any feature that is on and in neither list,
# so a new one that comes with an update is looked at before it is used.
CODEX_ALLOWED_FEATURES = (
    "api_key_cyber_access_programs", "api_key_model_discovery", "auth_elicitation", "bedrock_setup_wizard",
    "browser_annotation_api", "cli_daybreak", "code_mode_host", "code_mode_interrupt", "collaboration_modes",
    "compaction_image_budget", "content_item_kinds", "daemon_auto_start", "enable_request_compression",
    "fast_mode", "guardian_approval", "guardian_reuse_parent_compaction", "in_app_chat", "in_app_dictation",
    "in_app_updates", "in_app_voice", "incremental_tools", "instant_interrupt", "item_ids",
    "mcp_oauth_refresh_coordination", "mentions_v2", "realtime_conversation", "resize_all_images", "sqlite",
    "steer", "system_proxy_fallback", "terminal_resize_reflow", "tool_call_mcp_elicitation",
    "tool_search_always_defer_mcp_tools", "tui_app_server", "ultrafast_mode", "unbounded_connection_retries",
    "worktrees", "write_stdin_approval",
)

# Only these names are copied from the server's environment. Paid-key names and
# things like ANTHROPIC_BASE_URL can therefore never reach a CLI.
_ENV_ALLOW = ("PATH", "HOME", "USER", "LANG", "LC_ALL", "TMPDIR")


@dataclass
class Text:
    text: str


@dataclass
class Session:
    id: str


@dataclass
class Failed:
    kind: Literal["limit", "model", "login", "session", "other"]
    message: str


@dataclass
class Finished:
    """The job ended well. `answer` is Claude's final result text (None for Codex);
    Claude sometimes does not stream its answer, so the job runner shows `answer`
    only when the job produced no visible text."""
    answer: str | None = None


@dataclass
class Trouble:
    """A problem that is not final (the program may carry on)."""
    message: str


Event = Text | Session | Failed | Finished | Trouble


def claude_mcp_config(port: int) -> dict:
    return {"mcpServers": {"cad": {
        "type": "http",
        "url": f"http://127.0.0.1:{port}/mcp",
        "headers": {"Authorization": "Bearer ${CAD_JOB_TOKEN}"},
        "timeout": int(MCP_TIMEOUT_MS),
    }}}


def stdin_text(message: str, guide: str, first: bool) -> bytes:
    # The fixed header stops a message starting with "/" being taken as a command.
    body = f"{MESSAGE_HEADER}\n\n{message}"
    if first:
        body = f"{guide}\n\n---\n\n{body}"
    return body.encode("utf-8")


# ---- failure classification ---------------------------------------------------

_TOO_LONG = re.compile(
    r"\b(prompt|input|message|conversation|chat)\b.{0,20}\btoo long\b|\btoo long\b.{0,20}\bmodel\b"
    r"|context (window|length|limit)|too many tokens", re.I | re.S)
_LIMIT = re.compile(
    r"\b(usage|session|weekly|rate|daily|monthly|message|token|hourly|\d+-hour)\s+limits?\b"
    r"|\b(hit|reached|exceeded)\b.{0,60}\blimit\b|\blimit reached\b|\bquota\b|too many requests|\b429\b"
    r"|credit balance|out of credits?|\bcredits?\b.{0,20}\b(low|exhausted|ran out)\b", re.I | re.S)
_LOGIN = re.compile(
    r"\blog(ged)?[ -]?in\b|\blogin\b|\bsign(ed)?[ -]?(in|out)\b|\b401\b"
    r"|authenticat|\boauth\b|\bunauthorized\b"
    r"|\bsession has expired\b|\btoken\b.{0,30}\bexpired\b|\bexpired\b.{0,15}\btoken\b", re.I | re.S)
_CAPACITY = re.compile(r"\b(at capacity|overloaded)\b", re.I)
_MODEL = re.compile(r"\bmodels?\b", re.I)
# Only the phrases the programs really print; a lost chat makes Task 8 erase it.
_SESSION = re.compile(r"no conversation found|no rollout found", re.I)


def classify(message: str) -> Literal["limit", "model", "login", "session", "other"]:
    if _TOO_LONG.search(message):
        return "other"
    if _LIMIT.search(message):
        return "limit"
    if _LOGIN.search(message):
        return "login"
    if _CAPACITY.search(message):
        return "other"
    if _MODEL.search(message):
        return "model"
    if _SESSION.search(message):
        return "session"
    return "other"


# ---- shared helpers -----------------------------------------------------------------

def is_session_id(text: object) -> bool:
    """Only these can be put on a command line to go on with a chat."""
    try:
        return str(uuid.UUID(text)) == text.lower()
    except (ValueError, AttributeError, TypeError):
        return False


def _check(cli: str, model: str, effort: str, session_id: str | None) -> None:
    if model not in {m.id for m in load_models() if m.cli == cli}:
        raise ValueError(f"unknown {cli} model: {model!r}")
    if effort not in EFFORTS:
        raise ValueError(f"bad effort: {effort!r}")
    if session_id is not None and not is_session_id(session_id):
        raise ValueError(f"bad session id: {session_id!r}")


def clean_env() -> dict[str, str]:
    """All that a program gets to see of the server's environment."""
    env = {k: os.environ[k] for k in _ENV_ALLOW if k in os.environ}
    env.setdefault("LC_ALL", "C.UTF-8")
    return env


def _load(line: str) -> dict | None:
    try:
        obj = json.loads(line)
    except (ValueError, TypeError, RecursionError):
        return None
    return obj if isinstance(obj, dict) and isinstance(obj.get("type"), str) else None


class Adapter(Protocol):
    cli: str
    def command(self, model: str, effort: str, session_id: str | None) -> list[str]: ...
    def env(self, job_token: str) -> dict[str, str]: ...
    def parse(self, line: str) -> list[Event]: ...
    def usage_command(self) -> list[str]:
        """For the question how much of the plan is used, see usage.py."""


# ---- Claude -------------------------------------------------------------------------

class ClaudeAdapter:
    cli = "claude"

    def __init__(self, mcp_config: str = "/etc/ftccad/claude-mcp.json"):
        self.mcp_config = mcp_config

    def command(self, model: str, effort: str, session_id: str | None) -> list[str]:
        _check(self.cli, model, effort, session_id)
        cmd = ["claude", "-p", "--model", model, "--effort", effort]
        if session_id:
            cmd += ["--resume", session_id]
        return cmd + [
            "--output-format", "stream-json", "--verbose", "--include-partial-messages",
            "--restricted", "--tools", "", "--strict-mcp-config",
            "--mcp-config", self.mcp_config, "--allowedTools", "mcp__cad",
            "--permission-prompts", "none",
        ]

    def usage_command(self) -> list[str]:
        # Without the last option it saves the answer, with its private part, in a file of its own.
        return ["claude", "-p", "/usage", "--output-format", "json",
                "--restricted", "--tools", "", "--strict-mcp-config", "--no-session-persistence"]

    def env(self, job_token: str) -> dict[str, str]:
        return {**clean_env(), "CAD_JOB_TOKEN": job_token, "MCP_TOOL_TIMEOUT": MCP_TIMEOUT_MS,
                "CLAUDE_CODE_MCP_TOOL_IDLE_TIMEOUT": MCP_TIMEOUT_MS}

    def parse(self, line: str) -> list[Event]:
        obj = _load(line)
        if obj is None:
            return []
        kind = obj["type"]
        if kind == "system":
            if obj.get("subtype") == "init" and isinstance(obj.get("session_id"), str):
                return [Session(obj["session_id"])]
        elif kind == "stream_event":
            ev = obj.get("event")
            if not isinstance(ev, dict):
                return []
            if ev.get("type") == "content_block_delta":
                d = ev.get("delta")
                if isinstance(d, dict) and d.get("type") == "text_delta" and isinstance(d.get("text"), str):
                    return [Text(d["text"])]
            elif ev.get("type") == "content_block_stop":
                # A stop line does not say what kind of block ended, and we keep no
                # state. A block never stops in the middle of a text, so a break here
                # can't split one text, and every text block is followed by one, so
                # two texts never glue together. Blocks that are not text (thinking,
                # tool calls) add a harmless extra blank gap.
                return [Text("\n\n")]
        elif kind == "result":
            if obj.get("is_error") is not False:
                return [self._failed(obj)]
            answer = obj.get("result")
            return [Finished(answer if isinstance(answer, str) and answer.strip() else None)]
        # "assistant" lines repeat the streamed text (or carry an error that the
        # following "result" line reports), so they are ignored.
        return []

    @staticmethod
    def _failed(obj: dict) -> Failed:
        msg = obj.get("result")
        if not (isinstance(msg, str) and msg.strip()):
            errs = obj.get("errors")
            msg = "; ".join(str(e) for e in errs) if isinstance(errs, list) else ""
        if not msg.strip():
            msg = "Claude stopped with an error."
        return Failed(classify(msg), msg)


# ---- Codex --------------------------------------------------------------------------

def _codex_message(raw: object) -> str:
    """Codex nests a JSON error inside the message text; unwrap it when present."""
    if not isinstance(raw, str) or not raw.strip():
        return "Codex stopped with an error."
    try:
        obj = json.loads(raw)
    except (ValueError, RecursionError):
        return raw
    if isinstance(obj, dict):
        err = obj.get("error")
        for cand in (err.get("message") if isinstance(err, dict) else None, obj.get("message")):
            if isinstance(cand, str) and cand:
                return cand
    return raw


class CodexAdapter:
    cli = "codex"

    def __init__(self, mcp_port: int = 8788):
        self.mcp_port = mcp_port

    def command(self, model: str, effort: str, session_id: str | None) -> list[str]:
        _check(self.cli, model, effort, session_id)
        opts = [
            "--json", "--ignore-user-config", "--ignore-rules", "--skip-git-repo-check",
            "-m", model,
            "-c", f"model_reasoning_effort={effort}",
            "-c", "approval_policy=never",
            "-c", "web_search=disabled",
            "-c", f'mcp_servers.cad.url="http://127.0.0.1:{self.mcp_port}/mcp"',
            "-c", 'mcp_servers.cad.bearer_token_env_var="CAD_JOB_TOKEN"',
            "-c", "mcp_servers.cad.tool_timeout_sec=2000",
            "-c", 'mcp_servers.cad.default_tools_approval_mode="approve"',
            "-c", "mcp_servers.cad.required=true",
            *_CODEX_DISABLE,
        ]
        if session_id:
            return ["codex", "exec", "resume", session_id, *opts,
                    "-c", "sandbox_mode=read-only", "-"]
        return ["codex", "exec", "-s", "read-only", *opts, "-"]

    def usage_command(self) -> list[str]:
        """Our CAD tools are left out: no model runs that could use them."""
        return ["codex", "app-server", "-c", "approval_policy=never", "-c", "web_search=disabled",
                "-c", "sandbox_mode=read-only", *_CODEX_DISABLE]

    def env(self, job_token: str) -> dict[str, str]:
        return {**clean_env(), "CAD_JOB_TOKEN": job_token}

    def parse(self, line: str) -> list[Event]:
        obj = _load(line)
        if obj is None:
            return []
        kind = obj["type"]
        if kind == "thread.started" and isinstance(obj.get("thread_id"), str):
            return [Session(obj["thread_id"])]
        if kind == "turn.completed":
            return [Finished()]
        if kind == "turn.failed":
            err = obj.get("error")
            msg = _codex_message(err.get("message") if isinstance(err, dict) else None)
            return [Failed(classify(msg), msg)]
        if kind == "error":
            return [Trouble(_codex_message(obj.get("message")))]
        if kind == "item.completed":
            item = obj.get("item")
            if isinstance(item, dict):
                if item.get("type") == "agent_message" and isinstance(item.get("text"), str):
                    return [Text(item["text"]), Text("\n\n")]
                if item.get("type") == "error":
                    return [Trouble(_codex_message(item.get("message")))]
        return []
