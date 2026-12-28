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

from .models import id_of_line, load_models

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

# ---- helpers (subagents) inside a run ----
# Built here and by run-cli (lockdown.py) only; the server can't ask for any part of it.

# After the first tests on the Jetson (deploy/jetson/README.md, "Measured on the Jetson", 2026-12-18): on for
# Claude Code, whose helpers showed with their tool calls and stayed on the picked model. Off for Codex: its helpers'
# tool calls can't be watched yet, and no setting holds a Codex helper to the picked model (spec 11.3).
HELPERS_ON: dict[str, bool] = {"claude": True, "codex": False}
MAX_HELPERS = 3
SMALLEST_LINES = {"claude": "haiku", "codex": "luna"}      # for doctor's runs and the `trial` request
CAD_TOOLS = ("read_design", "write_design", "run_design", "take_pictures")

# Claude Code 2.1.346: `--tools Agent` gives the helper tool, whose tool uses are named "Agent"; the init line lists
# it as "Task". Both names are the helper tool.
CLAUDE_HELPER_TOOL = "Agent"
CLAUDE_HELPER_TOOL_NAMES = ("Agent", "Task")
# Claude Code 2.1.346: its built-in helper kinds (the init line's agents, and "fork", which it does not list).
# `--disallowedTools Agent(KIND)` refuses each of them ("Agent type 'KIND' has been denied by permission rule").
# `--tools` is the real guard: without this deny list a general-purpose and a fork helper both started, and each had
# only Agent and our mcp__cad__ tools, so `id`, reading a file and the web all failed. `--allowedTools` limits
# nothing here. The deny list is a second guard that keeps the kind (and so the tools and model) to cad-helper,
# which has no helper tool (task-1-report.md).
CLAUDE_BUILTIN_HELPERS = ("claude", "Explore", "general-purpose", "Plan", "statusline-setup", "web-fetch", "fork")
# Claude Code 2.1.346: the helpers' model. Alone it does not hold them (a helper call that asked for "sonnet" ran on
# sonnet); with CLAUDE_HELPER_MODEL_FORCE_ENV=1 beside it every helper runs on it, and the helper tool's calls
# carry no model (fixtures/cli/claude-helper-other-model.jsonl).
CLAUDE_HELPER_MODEL_ENV: str | None = "CLAUDE_CODE_SUBAGENT_MODEL"
CLAUDE_HELPER_MODEL_FORCE_ENV = "CLAUDE_CODE_SUBAGENT_MODEL_FORCE"
# Claude Code 2.1.346: at most this many helpers at once; a 4th call at once was refused ("Concurrent subagent limit
# reached. You can run 3 subagents at once."). CLAUDE_CODE_MAX_SUBAGENT_SPAWN_DEPTH is not set: our helper kind has
# no helper tool, so a helper can't start helpers, and no cheap run could show what the setting does.
CLAUDE_HELPER_LIMIT_ENV = "CLAUDE_CODE_MAX_CONCURRENT_SUBAGENTS"
CLAUDE_HELPER_KIND = "cad-helper"
CLAUDE_HELPER_PROMPT = (
    "You help the main assistant with one part of an FTC CAD job. You have only the CAD tools read_design, "
    "write_design, run_design and take_pictures: no shell, files or internet. Change the design only if the main "
    "assistant asked you to. All sizes are millimetres. End with a short report of what you found or did.")
CLAUDE_HELPER_DESCRIPTION = ("Does one part of an FTC CAD job with the CAD tools only: reading or measuring the "
                             "design, taking pictures, or one change the main assistant asks for.")

# Codex 0.177.1 (`codex features list` on the Jetson): `multi_agent` gives spawn_agent and its tools.
CODEX_HELPER_FEATURES = ("multi_agent",)
# Codex 0.177.1: `agents.max_threads` is read as `agents.max_concurrent_threads_per_session`; `agents.max_depth=1`
# lets no helper start helpers. No `-c` setting holds a helper's model there: `agents.default_subagent_model` is
# only a default that spawn_agent's `model` field overrides, and `multi_agent_v2.*` can't be set with `-c`.
CODEX_HELPER_SETTINGS: tuple[str, ...] = ("-c", f"agents.max_threads={MAX_HELPERS}", "-c", "agents.max_depth=1")


def claude_agents_json() -> str:
    """The one helper kind Claude Code gets (`--agents`): only our tools, on the job's own model."""
    return json.dumps({CLAUDE_HELPER_KIND: {
        "description": CLAUDE_HELPER_DESCRIPTION,
        "prompt": CLAUDE_HELPER_PROMPT,
        "tools": [f"mcp__cad__{tool}" for tool in CAD_TOOLS],
        "model": "inherit",
    }}, sort_keys=True, separators=(",", ":"))


def smallest_model(cli: str) -> str:
    """The id of the program's smallest model, whichever version of its line is in the list now."""
    return id_of_line(cli, SMALLEST_LINES[cli])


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


# ---- a helper's lines: they go to the app in a message of their own, never into the chat ----

@dataclass
class HelperStarted:
    id: str     # the program's id of the helper tool call
    task: str   # what the AI told the helper to do: its own words, like its chat text


@dataclass
class HelperText:
    id: str
    text: str


@dataclass
class HelperTool:
    id: str
    tool: str   # one of CAD_TOOLS; a helper's other tools are never named


@dataclass
class HelperEnded:
    """Also made for any tool result of the run's own: the job ignores ids that are no helper's."""
    id: str


Event = Text | Session | Failed | Finished | Trouble | HelperStarted | HelperText | HelperTool | HelperEnded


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


def _our_tool(name: object) -> str | None:
    """The short name of one of our CAD tools as the programs name it (`mcp__cad__run_design`), or None."""
    if isinstance(name, str) and name.startswith("mcp__cad__") and name[len("mcp__cad__"):] in CAD_TOOLS:
        return name[len("mcp__cad__"):]
    return None


def _blocks(obj: dict) -> list[dict]:
    """The content blocks of a Claude Code "assistant" or "user" line."""
    inner = obj.get("message")
    content = inner.get("content") if isinstance(inner, dict) else None
    return [block for block in content if isinstance(block, dict)] if isinstance(content, list) else []


def _load(line: str) -> dict | None:
    try:
        obj = json.loads(line)
    except (ValueError, TypeError, RecursionError):
        return None
    return obj if isinstance(obj, dict) and isinstance(obj.get("type"), str) else None


class Adapter(Protocol):
    cli: str
    def command(self, model: str, effort: str, session_id: str | None,
                helpers: bool | None = None) -> list[str]: ...
    def env(self, job_token: str) -> dict[str, str]: ...
    def helper_env(self, model: str) -> dict[str, str]:
        """For a run with helpers: set by run-cli (lockdown.py) on the Jetson, and by local_launcher for a
        program started as this user (launch.py); never asked for by the server."""
    def parse(self, line: str) -> list[Event]: ...
    def usage_command(self) -> list[str]:
        """For the question how much of the plan is used, see usage.py."""


# ---- Claude -------------------------------------------------------------------------

class ClaudeAdapter:
    cli = "claude"

    def __init__(self, mcp_config: str = "/etc/ftccad/claude-mcp.json"):
        self.mcp_config = mcp_config

    def command(self, model: str, effort: str, session_id: str | None,
                helpers: bool | None = None) -> list[str]:
        """`helpers` None: as HELPERS_ON says. With helpers Claude Code gets the helper tool, for our one
        helper kind only, beside our tools."""
        _check(self.cli, model, effort, session_id)
        if helpers is None:
            helpers = HELPERS_ON[self.cli]
        cmd = ["claude", "-p", "--model", model, "--effort", effort]
        if session_id:
            cmd += ["--resume", session_id]
        if helpers:
            tools = ["--tools", CLAUDE_HELPER_TOOL]
            allowed = ["--allowedTools", "mcp__cad", f"{CLAUDE_HELPER_TOOL}({CLAUDE_HELPER_KIND})",
                       "--disallowedTools", *(f"{CLAUDE_HELPER_TOOL}({kind})" for kind in CLAUDE_BUILTIN_HELPERS),
                       "--agents", claude_agents_json()]
        else:
            tools = ["--tools", ""]
            allowed = ["--allowedTools", "mcp__cad"]
        return cmd + [
            "--output-format", "stream-json", "--verbose", "--include-partial-messages",
            "--restricted", *tools, "--strict-mcp-config",
            "--mcp-config", self.mcp_config, *allowed,
            "--permission-prompts", "none",
        ]

    def helper_env(self, model: str) -> dict[str, str]:
        if not CLAUDE_HELPER_MODEL_ENV:
            return {}
        return {CLAUDE_HELPER_MODEL_ENV: model, CLAUDE_HELPER_MODEL_FORCE_ENV: "1",
                CLAUDE_HELPER_LIMIT_ENV: str(MAX_HELPERS)}

    def usage_command(self) -> list[str]:
        # Without the last option it saves the answer, with its private part, in a file of its own.
        return ["claude", "-p", "/usage", "--output-format", "json",
                "--restricted", "--tools", "", "--strict-mcp-config", "--no-session-persistence"]

    def name_command(self, model: str) -> list[str]:
        """The same question, which runs no model, with the lines of a run: the first one says which model this
        Claude Code runs for the name `model` (update.py). Tested with 2.1.353, 2.1.354 and 2.1.358."""
        return ["claude", "-p", "/usage", "--model", model, "--output-format", "stream-json", "--verbose",
                "--restricted", "--tools", "", "--strict-mcp-config", "--no-session-persistence"]

    def env(self, job_token: str) -> dict[str, str]:
        return {**clean_env(), "CAD_JOB_TOKEN": job_token, "MCP_TOOL_TIMEOUT": MCP_TIMEOUT_MS,
                "CLAUDE_CODE_MCP_TOOL_IDLE_TIMEOUT": MCP_TIMEOUT_MS}

    def parse(self, line: str) -> list[Event]:
        obj = _load(line)
        if obj is None:
            return []
        if obj.get("parent_tool_use_id") is not None:
            return self._helper_line(obj)   # never Text, whatever it holds
        kind = obj["type"]
        if kind == "system":
            subtype, call = obj.get("subtype"), obj.get("tool_use_id")
            if subtype == "init" and isinstance(obj.get("session_id"), str):
                return [Session(obj["session_id"])]
            # Claude Code 2.1.346 (fixtures/cli/claude-helpers.jsonl): a helper that really runs gets a
            # task_started line; a helper tool call that is refused gets none, so it is never shown.
            if subtype == "task_started" and isinstance(call, str):
                task = next((t for t in (obj.get("prompt"), obj.get("description")) if isinstance(t, str) and t.strip()),
                            "")
                return [HelperStarted(call, task.strip())]
            if subtype == "task_notification" and isinstance(call, str):
                # Its summary is the helper's own report, in its own words (the framed hand-back in the tool
                # result is for the run, and is not read).
                summary = obj.get("summary")
                text = [HelperText(call, summary)] if isinstance(summary, str) and summary.strip() else []
                return [*text, HelperEnded(call)]
        elif kind == "user":
            # The run's own tool results; a helper's ends with the result of its helper tool call.
            return [HelperEnded(block["tool_use_id"]) for block in _blocks(obj)
                    if block.get("type") == "tool_result" and isinstance(block.get("tool_use_id"), str)]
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
    def _helper_line(obj: dict) -> list[Event]:
        """A line that names a helper tool call as its parent is that helper's (Claude Code 2.1.346). Only its
        complete "assistant" lines are read: their text, and the tools it calls, by our short names only. Its
        streamed pieces, if any, would repeat that text."""
        helper = obj["parent_tool_use_id"]
        if not isinstance(helper, str) or obj["type"] != "assistant":
            return []
        events: list[Event] = []
        for block in _blocks(obj):
            if block.get("type") == "text" and isinstance(block.get("text"), str) and block["text"].strip():
                events.append(HelperText(helper, block["text"]))
            elif block.get("type") == "tool_use" and (tool := _our_tool(block.get("name"))) is not None:
                events.append(HelperTool(helper, tool))
        return events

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

    def command(self, model: str, effort: str, session_id: str | None,
                helpers: bool | None = None) -> list[str]:
        """`helpers` None: as HELPERS_ON says. With helpers only CODEX_HELPER_FEATURES are switched on,
        with CODEX_HELPER_SETTINGS."""
        _check(self.cli, model, effort, session_id)
        if helpers is None:
            helpers = HELPERS_ON[self.cli]
        features = _CODEX_DISABLE
        if helpers:
            features = [arg for feature in CODEX_DISABLED_FEATURES if feature not in CODEX_HELPER_FEATURES
                        for arg in ("--disable", feature)]
            features += [arg for feature in CODEX_HELPER_FEATURES for arg in ("--enable", feature)]
            features += CODEX_HELPER_SETTINGS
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
            *features,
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

    def helper_env(self, model: str) -> dict[str, str]:
        return {}

    def parse(self, line: str) -> list[Event]:
        """No Helper* events: no Codex run with helpers has been recorded yet (Codex 0.177.1; its helpers stay off,
        and the recording follows the Codex tools fix), so no event of its JSON output can be named as a helper's
        with certainty. Until then a helper's lines would be read as the run's own."""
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
