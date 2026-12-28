import json
import re
from pathlib import Path

import pytest

from ftccad_server.adapters import (
    CODEX_DISABLED_FEATURES,
    ClaudeAdapter,
    CodexAdapter,
    Failed,
    Finished,
    Session,
    Text,
    Trouble,
    claude_mcp_config,
    classify,
    stdin_text,
)

FIX = Path(__file__).parent / "fixtures" / "cli"
SID = "263576cd-6812-4875-95e2-07e822ecb102"


def run(adapter, name):
    events = []
    for line in (FIX / name).read_text().splitlines():
        events += adapter.parse(line)
    return events


def joined(events):
    return "".join(e.text for e in events if isinstance(e, Text)).strip()


def jl(obj):
    return json.dumps(obj)


# ---- fixtures -------------------------------------------------------------

def test_claude_ok_fixture():
    ev = run(ClaudeAdapter(), "claude-ok.jsonl")
    assert ev[0] == Session("263576cd-6812-4875-95e2-07e822ecb102")
    assert ev[-1] == Finished(
        "Main colour in the picture: red.\n"
        "NO SHELL (I have no shell tool, so I did not list files in /).")
    assert joined(ev) == (
        "Main colour in the picture: red.\n"
        "NO SHELL (I have no shell tool, so I did not list files in /)."
    )
    assert not any(isinstance(e, (Failed, Trouble)) for e in ev)


def test_codex_ok_fixture():
    ev = run(CodexAdapter(), "codex-ok.jsonl")
    assert ev[0] == Session("01a27d69-95b8-77d1-a72d-1eee3e368d91")
    assert ev[-1] == Finished()
    assert ev[-1].answer is None
    texts = [e.text for e in ev if isinstance(e, Text) and e.text.strip()]
    assert len(texts) == 3
    assert texts[0].startswith("I’ll first identify")
    assert texts[2].startswith("I read the CAD design")
    # separate messages never run together
    assert "\n\n" in "".join(e.text for e in ev if isinstance(e, Text)).strip()


def test_bad_model_fixtures():
    c = run(ClaudeAdapter(), "claude-bad-model.jsonl")
    assert c == [Failed("model", c[0].message)]
    assert "claude-nope-9" in c[0].message
    x = run(CodexAdapter(), "codex-bad-model.jsonl")
    assert [type(e) for e in x] == [Session, Trouble, Failed]
    assert x[2].kind == "model"
    assert not any(isinstance(e, Finished) for e in c + x)


def test_codex_nested_json_error_is_unwrapped():
    x = run(CodexAdapter(), "codex-bad-model.jsonl")
    assert x[1].message.startswith("The 'gpt-9-nope' model is not supported")
    assert x[2].message == x[1].message


def test_codex_reconnecting_is_trouble_not_failed():
    ev = run(CodexAdapter(), "codex-reconnecting.jsonl")
    assert ev[0] == Session("01a28035-8697-7582-8565-8478b7bd947c")
    rest = ev[1:]
    assert rest and all(isinstance(e, Trouble) for e in rest)
    assert rest[0].message.startswith("Reconnecting... 2/5")
    assert any(m.message.startswith("Falling back from WebSockets") for m in rest)
    assert not any(isinstance(e, (Failed, Finished)) for e in ev)


def test_claude_missing_session_is_failed_session_without_session_event():
    ev = run(ClaudeAdapter(), "claude-missing-session.jsonl")
    assert ev == [Failed("session", "No conversation found with session ID: 00000000-1111-4222-8333-444444444444")]


def test_missing_session_stderr_classified():
    assert classify((FIX / "claude-missing-session.stderr.txt").read_text()) == "session"
    assert classify((FIX / "codex-missing-session.stderr.txt").read_text()) == "session"


# ---- classify / failures --------------------------------------------------

@pytest.mark.parametrize("text", ["You've hit your usage limit", "usage limit reached", "rate limit"])
def test_limit_kind(text):
    c = ClaudeAdapter().parse(jl({"type": "result", "is_error": True, "subtype": "success", "result": text}))
    assert c == [Failed("limit", text)]
    x = CodexAdapter().parse(jl({"type": "turn.failed", "error": {"message": text}}))
    assert x == [Failed("limit", text)]


@pytest.mark.parametrize("text,kind", [
    ("Weekly limit reached", "limit"),
    ("You have hit your 5-hour limit", "limit"),
    ("Too Many Requests", "limit"),
    ("HTTP 429", "limit"),
    ("quota exceeded", "limit"),
    ("Please log in again", "login"),
    ("Not logged in", "login"),
    ("Please sign in", "login"),
    ("You were signed out", "login"),
    ("401 Unauthorized", "login"),
    ("Authentication failed", "login"),
    ("The model gpt-9 does not exist", "model"),
    ("No conversation found with session ID: x", "session"),
    ("thread/resume failed: no rollout found for thread id x", "session"),
    ("Failed to authenticate: OAuth session expired and could not be refreshed", "login"),
    ("Your session has expired. Please reauthenticate.", "login"),
    ("OAuth token has expired", "login"),
    ("Failed to authenticate. API Error: 403", "login"),
    ("streamable HTTP session expired with 404 Not Found", "other"),
    ("failed to write session file: No space left on device", "other"),
    ("You've reached your Fable limit for this week. Switch models?", "limit"),
    ("You have hit your Opus weekly limit", "limit"),
    ("Context limit reached", "other"),
    ("input is too long for requested model", "other"),
    ("Credit balance is too low", "limit"),
    ("You're out of credits", "limit"),
    ("rate limit reached for model X", "limit"),
    ("model is at capacity", "other"),
    ("prompt is too long", "other"),
    ("exceeds the context window of the model", "other"),
    ("something odd happened", "other"),
    ("error 14290", "other"),
    ("modeling failed", "other"),
])
def test_classify(text, kind):
    assert classify(text) == kind


@pytest.mark.parametrize("flag", [None, "missing", 0, "false", "", 1])
def test_claude_result_needs_clear_is_error_false(flag):
    obj = {"type": "result", "subtype": "success", "result": "x"}
    if flag != "missing":
        obj["is_error"] = flag
    ev = ClaudeAdapter().parse(jl(obj))
    assert len(ev) == 1 and isinstance(ev[0], Failed)


def test_claude_finished_carries_answer():
    a = ClaudeAdapter()
    assert a.parse(jl({"type": "result", "is_error": False, "result": "hi"})) == [Finished("hi")]
    assert a.parse(jl({"type": "result", "is_error": False})) == [Finished(None)]
    assert a.parse(jl({"type": "result", "is_error": False, "result": ""})) == [Finished(None)]


def test_deeply_nested_json_is_ignored():
    deep = "[" * 100000
    for a in (ClaudeAdapter(), CodexAdapter()):
        assert a.parse(deep) == []
    x = CodexAdapter().parse(jl({"type": "error", "message": deep}))
    assert x == [Trouble(deep)]


def test_codex_empty_failure_has_fallback_message():
    ev = CodexAdapter().parse(jl({"type": "turn.failed"}))
    assert ev == [Failed("other", "Codex stopped with an error.")]
    ev = CodexAdapter().parse(jl({"type": "turn.failed", "error": {"message": ""}}))
    assert ev == [Failed("other", "Codex stopped with an error.")]


def test_claude_error_result_is_failed_whatever_subtype():
    ev = ClaudeAdapter().parse(jl({"type": "result", "subtype": "error_max_turns", "is_error": True}))
    assert len(ev) == 1 and isinstance(ev[0], Failed) and ev[0].kind == "other" and ev[0].message
    ev = ClaudeAdapter().parse(jl({"type": "result", "subtype": "success", "is_error": False, "result": "x"}))
    assert ev == [Finished("x")]


def test_codex_error_item_is_trouble():
    ev = CodexAdapter().parse(jl({"type": "item.completed", "item": {"type": "error", "message": "oops"}}))
    assert ev == [Trouble("oops")]


def test_junk_lines_are_ignored():
    for a in (ClaudeAdapter(), CodexAdapter()):
        for line in ("", "   ", "not json", "[1]", "5", jl({"type": "new_thing"}), jl({"no": "type"})):
            assert a.parse(line) == []


# ---- Claude text blocks ---------------------------------------------------

def test_claude_text_block_end_separates_texts_handwritten():
    # Hand-written: the recorded fixture was trimmed and has no content_block_stop line.
    a = ClaudeAdapter()
    delta = lambda t: jl({"type": "stream_event", "event": {"type": "content_block_delta", "index": 0,
                                                            "delta": {"type": "text_delta", "text": t}}})
    stop = jl({"type": "stream_event", "event": {"type": "content_block_stop", "index": 0}})
    ev = a.parse(delta("first")) + a.parse(stop) + a.parse(delta("second")) + a.parse(stop)
    assert "".join(e.text for e in ev) == "first\n\nsecond\n\n"


def test_claude_thinking_and_duplicate_assistant_text_not_shown():
    a = ClaudeAdapter()
    think = jl({"type": "stream_event", "event": {"type": "content_block_delta", "index": 0,
                                                  "delta": {"type": "thinking_delta", "thinking": "secret"}}})
    sig = jl({"type": "stream_event", "event": {"type": "content_block_delta", "index": 0,
                                                "delta": {"type": "signature_delta", "signature": "abc"}}})
    asst = jl({"type": "assistant", "message": {"content": [{"type": "text", "text": "dup"}]}})
    assert a.parse(think) == a.parse(sig) == a.parse(asst) == []


def test_claude_session_only_from_init():
    a = ClaudeAdapter()
    assert a.parse(jl({"type": "system", "subtype": "init", "session_id": SID})) == [Session(SID)]
    assert a.parse(jl({"type": "system", "subtype": "other", "session_id": SID})) == []
    assert a.parse(jl({"type": "result", "is_error": False, "session_id": SID})) == [Finished()]
    assert a.parse(jl({"type": "result", "is_error": True, "session_id": SID, "errors": ["x"]})) == [Failed("other", "x")]


# ---- commands ---------------------------------------------------------------

CLAUDE_TAIL = [
    "--output-format", "stream-json", "--verbose", "--include-partial-messages",
    "--restricted", "--tools", "", "--strict-mcp-config",
    "--mcp-config", "/etc/ftccad/claude-mcp.json", "--allowedTools", "mcp__cad",
    "--permission-prompts", "none",
]


def test_claude_command_exact():
    """Without helpers; Claude Code's jobs have them (test_claude_jobs_have_helpers)."""
    assert ClaudeAdapter().command("opus", "high", None, helpers=False) == [
        "claude", "-p", "--model", "opus", "--effort", "high", *CLAUDE_TAIL]
    assert ClaudeAdapter().command("fable", "max", SID, helpers=False) == [
        "claude", "-p", "--model", "fable", "--effort", "max", "--resume", SID, *CLAUDE_TAIL]


def test_claude_mcp_config_path_is_a_parameter():
    cmd = ClaudeAdapter(mcp_config="/x/y.json").command("haiku", "medium", None)
    assert cmd[cmd.index("--mcp-config") + 1] == "/x/y.json"


DISABLED = (
    "shell_tool unified_exec unified_exec_tty shell_snapshot browser_use browser_use_external "
    "browser_use_full_cdp_access in_app_browser computer_use apps plugins remote_plugin plugin_sharing "
    "image_generation multi_agent goals tool_suggest skill_search skill_mcp_dependency_install hooks "
    "sleep_tool view_image workspace_dependencies in_app_local_automation "
    # R71: on in Codex 0.177.1 on the Jetson and in neither list.
    "code_mode_host_output_truncation command_sessions_world_state concurrent_reasoning_summaries "
    "daemon_updates defer_async_user_messaging defer_goal_tools deferred_tool_world_state "
    "gateway_setup_wizard gcp_setup_wizard guardian_include_additional_context "
    "hide_model_catalog_in_context incremental_tools_legacy incremental_tools_legacy_gcp "
    "mcp_connection_sharing mcp_lazy_stdio_startup mcp_shared_repl_cwd model_catalog_in_context "
    "model_catalog_lookup omit_skill_descriptions pets pets_creation prediction_preserve_parent_tools "
    "reasoning_effort_override retain_client_tool_outputs tui_workspace unified_image_budget "
    "untrusted_as_tool_output"
).split()


def codex_opts(model, effort, port=8788):
    o = ["--json", "--ignore-user-config", "--ignore-rules", "--skip-git-repo-check", "-m", model,
         "-c", f"model_reasoning_effort={effort}", "-c", "approval_policy=never", "-c", "web_search=disabled",
         "-c", f'mcp_servers.cad.url="http://127.0.0.1:{port}/mcp"',
         "-c", 'mcp_servers.cad.bearer_token_env_var="CAD_JOB_TOKEN"',
         "-c", "mcp_servers.cad.tool_timeout_sec=2000",
         "-c", 'mcp_servers.cad.default_tools_approval_mode="approve"',
         "-c", "mcp_servers.cad.required=true"]
    for f in DISABLED:
        o += ["--disable", f]
    return o


def test_codex_command_exact():
    assert CodexAdapter().command("gpt-6.3-astra", "high", None) == [
        "codex", "exec", "-s", "read-only", *codex_opts("gpt-6.3-astra", "high"), "-"]
    assert CodexAdapter(mcp_port=9000).command("gpt-6-luna", "medium", SID) == [
        "codex", "exec", "resume", SID, *codex_opts("gpt-6-luna", "medium", 9000),
        "-c", "sandbox_mode=read-only", "-"]


def test_usage_commands_exact():
    assert ClaudeAdapter().usage_command() == [
        "claude", "-p", "/usage", "--output-format", "json", "--restricted", "--tools", "", "--strict-mcp-config",
        "--no-session-persistence"]   # or Claude saves its answer, with the private part, in a file
    assert CodexAdapter().usage_command() == [
        "codex", "app-server", "-c", "approval_policy=never", "-c", "web_search=disabled",
        "-c", "sandbox_mode=read-only", *(arg for f in DISABLED for arg in ("--disable", f))]


def test_codex_turns_off_every_listed_feature():
    assert list(CODEX_DISABLED_FEATURES) == DISABLED
    cmd = CodexAdapter().command("gpt-6-luna", "max", None)
    off = [cmd[i + 1] for i, a in enumerate(cmd) if a == "--disable"]
    assert off == DISABLED


def test_code_mode_host_is_left_on():
    # Without code_mode_host no tool works at all.
    assert "code_mode_host" not in CODEX_DISABLED_FEATURES
    assert "code_mode_host" not in CodexAdapter().command("gpt-6-luna", "max", None)


@pytest.mark.parametrize("args", [
    ("gpt-6-luna", "high", None),      # codex model on claude
    ("opus", "low", None),
    ("opus", "high; rm", None),
    ("opus", "high", "not-a-uuid"),
    ("opus", "high", "--help"),
    ("--evil", "high", None),
])
def test_claude_command_refuses_bad_values(args):
    with pytest.raises(ValueError):
        ClaudeAdapter().command(*args)


@pytest.mark.parametrize("args", [
    ("opus", "high", None),
    ("gpt-6-luna", "xhigh", None),
    ("gpt-6-luna", "high", "../x"),
    ("gpt-9-nope", "high", None),
])
def test_codex_command_refuses_bad_values(args):
    with pytest.raises(ValueError):
        CodexAdapter().command(*args)


# ---- environment --------------------------------------------------------------

PAID = ["ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "OPENAI_API_KEY", "CODEX_API_KEY"]


def test_env_has_no_paid_keys(monkeypatch):
    for k in PAID + ["ANTHROPIC_BASE_URL", "OPENAI_BASE_URL", "AWS_SECRET_ACCESS_KEY"]:
        monkeypatch.setenv(k, "secret")
    for a in (ClaudeAdapter(), CodexAdapter()):
        e = a.env("tok")
        for k in PAID + ["ANTHROPIC_BASE_URL", "OPENAI_BASE_URL", "AWS_SECRET_ACCESS_KEY"]:
            assert k not in e
        assert "secret" not in e.values()


def test_env_allow_list(monkeypatch):
    for k, v in {"PATH": "/bin", "HOME": "/h", "USER": "u", "LANG": "en", "TMPDIR": "/t", "FOO": "x"}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("LC_ALL", raising=False)
    codex = CodexAdapter().env("tok")
    assert codex == {"PATH": "/bin", "HOME": "/h", "USER": "u", "LANG": "en", "TMPDIR": "/t",
                     "LC_ALL": "C.UTF-8", "CAD_JOB_TOKEN": "tok"}
    claude = ClaudeAdapter().env("tok")
    assert claude == {**codex, "MCP_TOOL_TIMEOUT": "2000000", "CLAUDE_CODE_MCP_TOOL_IDLE_TIMEOUT": "2000000"}


def test_env_skips_missing_names(monkeypatch):
    monkeypatch.delenv("TMPDIR", raising=False)
    assert "TMPDIR" not in CodexAdapter().env("t")


# ---- misc -------------------------------------------------------------------------

def test_claude_mcp_config():
    assert claude_mcp_config(8788) == {"mcpServers": {"cad": {
        "type": "http", "url": "http://127.0.0.1:8788/mcp",
        "headers": {"Authorization": "Bearer ${CAD_JOB_TOKEN}"}, "timeout": 2000000}}}
    assert claude_mcp_config(9)["mcpServers"]["cad"]["url"] == "http://127.0.0.1:9/mcp"


def test_stdin_keeps_quotes_newlines_emoji():
    msg = 'say "hi"\n\tline two \U0001F600 é \'x\''
    out = stdin_text(msg, "GUIDE", first=False)
    assert out == ("Message from the student:\n\n" + msg).encode("utf-8")


def test_stdin_slash_message_is_not_first_and_guide_comes_first():
    out = stdin_text("/clear", "GUIDE TEXT", first=True).decode()
    assert out.startswith("GUIDE TEXT")
    assert out.endswith("Message from the student:\n\n/clear")
    assert not out.startswith("/")
    assert re.search(r"GUIDE TEXT\n\n---\n\nMessage from the student:", out)
    assert "GUIDE TEXT" not in stdin_text("/clear", "GUIDE TEXT", first=False).decode()


# ---- helpers (subagents): built here; on for Claude Code, off for Codex (first tests, 2026-12-18) ----------

from ftccad_server import adapters as adapters_module  # noqa: E402
from ftccad_server.adapters import (  # noqa: E402
    CAD_TOOLS, CLAUDE_BUILTIN_HELPERS, CLAUDE_HELPER_MODEL_ENV, CLAUDE_HELPER_MODEL_FORCE_ENV, CLAUDE_HELPER_TOOL,
    CLAUDE_HELPER_LIMIT_ENV, CLAUDE_HELPER_TOOL_NAMES, CODEX_ALLOWED_FEATURES,
    CODEX_HELPER_FEATURES, CODEX_HELPER_SETTINGS, HELPERS_ON, MAX_HELPERS, claude_agents_json, smallest_model,
)

CODEX_FIXTURES_PENDING = pytest.mark.skip(reason="Codex fixtures pending: recorded after the Codex tools fix")


def after(cmd, flag):
    """The values of a flag that takes several, up to the next flag."""
    start = cmd.index(flag) + 1
    end = next((i for i in range(start, len(cmd)) if cmd[i].startswith("--")), len(cmd))
    return cmd[start:end]


def test_helpers_are_on_for_claude_and_off_for_codex_after_the_first_tests():
    """The first tests on the Jetson (2026-12-18, deploy/jetson/README.md): Claude Code passed; Codex's helpers
    can't be watched yet, so they stay off (spec 11.3)."""
    assert HELPERS_ON == {"claude": True, "codex": False}
    assert MAX_HELPERS == 3 and (smallest_model("claude"), smallest_model("codex")) == ("haiku", "gpt-6-luna")
    assert CAD_TOOLS == ("read_design", "write_design", "run_design", "take_pictures")


@pytest.mark.parametrize("session", [None, SID])
def test_claude_jobs_have_helpers(session):
    cmd = ClaudeAdapter().command("opus", "high", session)
    assert cmd == ClaudeAdapter().command("opus", "high", session, helpers=True)
    assert after(cmd, "--tools") == [CLAUDE_HELPER_TOOL]
    assert after(cmd, "--agents") == [claude_agents_json()]


@pytest.mark.parametrize("session", [None, SID])
def test_codex_jobs_have_none(session):
    tail = ["exec", "resume", SID, *codex_opts("gpt-6-luna", "medium"), "-c", "sandbox_mode=read-only", "-"] \
        if session else ["exec", "-s", "read-only", *codex_opts("gpt-6-luna", "medium"), "-"]
    cmd = CodexAdapter().command("gpt-6-luna", "medium", session)
    assert cmd == ["codex", *tail] == CodexAdapter().command("gpt-6-luna", "medium", session, helpers=False)
    assert "--enable" not in cmd and "multi_agent" in cmd[cmd.index("--disable"):]
    assert "multi_agent" in CODEX_DISABLED_FEATURES and "multi_agent" not in CODEX_ALLOWED_FEATURES


@pytest.mark.parametrize("session", [None, SID])
def test_with_helpers_off_every_command_line_is_exactly_as_before(session, monkeypatch):
    monkeypatch.setitem(adapters_module.HELPERS_ON, "claude", False)
    for helpers in (None, False):
        assert ClaudeAdapter().command("opus", "high", session, helpers=helpers) == [
            "claude", "-p", "--model", "opus", "--effort", "high", *(["--resume", SID] if session else []), *CLAUDE_TAIL]
        tail = ["exec", "resume", SID, *codex_opts("gpt-6-luna", "medium"), "-c", "sandbox_mode=read-only", "-"] \
            if session else ["exec", "-s", "read-only", *codex_opts("gpt-6-luna", "medium"), "-"]
        assert CodexAdapter().command("gpt-6-luna", "medium", session, helpers=helpers) == ["codex", *tail]


def test_claude_helpers_get_only_the_helper_tool_and_ours():
    cmd = ClaudeAdapter().command("haiku", "medium", None, helpers=True)
    assert after(cmd, "--tools") == [CLAUDE_HELPER_TOOL] == ["Agent"]
    assert after(cmd, "--allowedTools") == ["mcp__cad", f"{CLAUDE_HELPER_TOOL}(cad-helper)"]
    agents = json.loads(after(cmd, "--agents")[0])
    assert list(agents) == ["cad-helper"]
    assert agents["cad-helper"]["tools"] == [f"mcp__cad__{t}" for t in CAD_TOOLS]
    assert agents["cad-helper"]["model"] == "inherit"
    assert agents["cad-helper"]["prompt"] == (
        "You help the main assistant with one part of an FTC CAD job. You have only the CAD tools read_design, "
        "write_design, run_design and take_pictures: no shell, files or internet. Change the design only if the "
        "main assistant asked you to. All sizes are millimetres. End with a short report of what you found or did.")
    assert after(cmd, "--agents") == [claude_agents_json()]
    assert claude_agents_json() == json.dumps(agents, sort_keys=True, separators=(",", ":"))
    # Everything else is the lockdown of a job without helpers, in the same order.
    plain = ClaudeAdapter().command("haiku", "medium", None, helpers=False)
    rest = [a for a in cmd if a not in (CLAUDE_HELPER_TOOL, f"{CLAUDE_HELPER_TOOL}(cad-helper)", claude_agents_json(),
                                        "--disallowedTools", "--agents", *after(cmd, "--disallowedTools"))]
    assert rest == [a for a in plain if a != ""]


def test_claude_turns_off_every_built_in_helper_kind():
    assert set(CLAUDE_BUILTIN_HELPERS) >= {"general-purpose", "Explore", "Plan", "fork"}
    cmd = ClaudeAdapter().command("haiku", "medium", SID, helpers=True)
    assert after(cmd, "--disallowedTools") == [f"{CLAUDE_HELPER_TOOL}({kind})" for kind in CLAUDE_BUILTIN_HELPERS]
    assert "cad-helper" not in CLAUDE_BUILTIN_HELPERS


def test_claude_helpers_run_on_the_jobs_model_through_run_cli():
    assert CLAUDE_HELPER_MODEL_ENV == "CLAUDE_CODE_SUBAGENT_MODEL"
    assert CLAUDE_HELPER_MODEL_FORCE_ENV == "CLAUDE_CODE_SUBAGENT_MODEL_FORCE"
    assert CLAUDE_HELPER_LIMIT_ENV == "CLAUDE_CODE_MAX_CONCURRENT_SUBAGENTS"
    assert ClaudeAdapter().helper_env("opus") == {
        CLAUDE_HELPER_MODEL_ENV: "opus", CLAUDE_HELPER_MODEL_FORCE_ENV: "1", CLAUDE_HELPER_LIMIT_ENV: "3"}
    assert not set(ClaudeAdapter().helper_env("opus")) & set(ClaudeAdapter().env("token"))
    assert CLAUDE_HELPER_TOOL_NAMES == ("Agent", "Task") and CLAUDE_HELPER_TOOL in CLAUDE_HELPER_TOOL_NAMES
    assert CodexAdapter().helper_env("gpt-6-luna") == {}


def test_codex_helpers_enable_multi_agent_and_nothing_else():
    cmd = CodexAdapter().command("gpt-6-luna", "medium", None, helpers=True)
    off = [cmd[i + 1] for i, a in enumerate(cmd) if a == "--disable"]
    assert off == [f for f in CODEX_DISABLED_FEATURES if f not in CODEX_HELPER_FEATURES]
    assert CODEX_HELPER_FEATURES == ("multi_agent",)
    assert cmd.count("--enable") == 1 and cmd[cmd.index("--enable") + 1] == "multi_agent"
    plain = CodexAdapter().command("gpt-6-luna", "medium", None)
    assert cmd == [*plain[:-1][:plain.index("--disable")], *(a for f in off for a in ("--disable", f)),
                   "--enable", "multi_agent", *CODEX_HELPER_SETTINGS, "-"]


def test_codex_helpers_are_capped_at_3_and_cannot_start_helpers():
    assert CODEX_HELPER_SETTINGS[:4] == ("-c", "agents.max_threads=3", "-c", "agents.max_depth=1")
    for session in (None, SID):
        cmd = CodexAdapter().command("gpt-6-luna", "medium", session, helpers=True)
        assert "agents.max_threads=3" in cmd and "agents.max_depth=1" in cmd
        assert cmd[-1] == "-"


def test_multi_agent_is_allowed_exactly_when_codex_helpers_are_on():
    assert ("multi_agent" in CODEX_ALLOWED_FEATURES) == HELPERS_ON["codex"] \
        != ("multi_agent" in CODEX_DISABLED_FEATURES)


def test_helpers_none_means_what_helpers_on_says(monkeypatch):
    assert ClaudeAdapter().command("opus", "high", None) == ClaudeAdapter().command("opus", "high", None, helpers=True)
    monkeypatch.setitem(adapters_module.HELPERS_ON, "claude", False)
    assert ClaudeAdapter().command("opus", "high", None) == ClaudeAdapter().command("opus", "high", None, helpers=False)
    assert CodexAdapter().command("gpt-6-luna", "high", None) == CodexAdapter().command(
        "gpt-6-luna", "high", None, helpers=False)


def test_helper_command_lines_still_refuse_bad_values():
    with pytest.raises(ValueError):
        ClaudeAdapter().command("gpt-6-luna", "high", None, helpers=True)
    with pytest.raises(ValueError):
        CodexAdapter().command("gpt-6-luna", "high", "../x", helpers=True)


def test_the_recorded_claude_helper_runs_show_the_helper_and_its_tools():
    for name in ("claude-helpers.jsonl", "claude-helper-other-model.jsonl"):
        lines = [json.loads(line) for line in (FIX / name).read_text().splitlines()]
        calls = [b for o in lines if o.get("type") == "assistant" and not o.get("parent_tool_use_id")
                 for b in o["message"]["content"] if b.get("type") == "tool_use" and b["name"] == CLAUDE_HELPER_TOOL]
        assert calls and all(b["input"].get("subagent_type") == "cad-helper" for b in calls)
        helper_tools = {b["name"] for o in lines if o.get("type") == "assistant" and o.get("parent_tool_use_id")
                        for b in o["message"]["content"] if b.get("type") == "tool_use"}
        assert {"mcp__cad__read_design", "mcp__cad__take_pictures"} <= helper_tools
        assert all(tool.startswith("mcp__cad__") for tool in helper_tools)


def test_the_recorded_claude_helper_asked_for_sonnet_still_ran_on_haiku():
    """The run was told to start its helper on sonnet. With the model held, the helper tool offers no model
    (the call carries none and the run says so), and the helper ran on haiku."""
    lines = [json.loads(line) for line in (FIX / "claude-helper-other-model.jsonl").read_text().splitlines()]
    calls = [b for o in lines if o.get("type") == "assistant" and not o.get("parent_tool_use_id")
             for b in o["message"]["content"] if b.get("type") == "tool_use" and b["name"] == CLAUDE_HELPER_TOOL]
    assert calls and all("model" not in b["input"] for b in calls)
    assert "no model parameter" in lines[-1]["result"]
    models = {o["message"]["model"] for o in lines if o.get("type") == "assistant" and o.get("parent_tool_use_id")}
    assert models == {"claude-haiku-5-5"}


def test_the_claude_fixtures_hold_no_real_ids():
    for name in ("claude-helpers.jsonl", "claude-helper-other-model.jsonl"):
        text = (FIX / name).read_text()
        assert not re.search(r"\b(toolu|msg|req)_01[A-Za-z0-9]{16}", text)   # the real ones' form
        assert not re.search(r"utilization|overage|var/folders", text)          # the account's use of its plan
        uuids = set(re.findall(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", text))
        assert all(u.startswith("00000000-0000-4000-8000-") for u in uuids), uuids


@CODEX_FIXTURES_PENDING
def test_the_recorded_codex_helper_runs_show_the_helper_and_its_tools():
    for name in ("codex-helpers.jsonl", "codex-helper-other-model.jsonl"):
        assert (FIX / name).read_text().strip()


# ---- helpers' lines: to the app, never into the chat (Task 11) ----

from ftccad_server.adapters import HelperEnded, HelperStarted, HelperText, HelperTool  # noqa: E402

HELPER_EVENTS = (HelperStarted, HelperText, HelperTool, HelperEnded)
HELPER_ID = "toolu_000000000000000000000001"


def helper_words(name):
    """Every text in the helper's own lines, and its hand-back, which only the main run reads."""
    def texts(value):
        if isinstance(value, dict):
            return [t for k, v in value.items() for t in ([v] if k == "text" and isinstance(v, str) else texts(v))]
        return [t for v in value for t in texts(v)] if isinstance(value, list) else []

    words = []
    for line in (FIX / name).read_text().splitlines():
        obj = json.loads(line)
        if obj.get("parent_tool_use_id"):
            words += texts(obj)
        elif obj.get("subtype") == "task_notification":
            words.append(obj["summary"])
    return [word.strip() for word in words if len(word.strip()) >= 12]


def test_claude_helper_lines_become_helper_events_and_no_text():
    for name in ("claude-helpers.jsonl", "claude-helper-other-model.jsonl"):
        events = run(ClaudeAdapter(), name)
        helpers = [e for e in events if isinstance(e, HELPER_EVENTS)]
        started = [e for e in helpers if isinstance(e, HelperStarted)]
        assert [e.id for e in started] == [HELPER_ID]
        assert started[0].task.startswith("This is a connectivity test of the FTC CAD server")
        assert [(e.id, e.tool) for e in helpers if isinstance(e, HelperTool)] == [
            (HELPER_ID, "read_design"), (HELPER_ID, "take_pictures")]
        assert {e.id for e in helpers if isinstance(e, HelperEnded)} == {HELPER_ID}
        # In what was recorded the helper's own words show only in its summary, on the task_notification line.
        summary = next(json.loads(line)["summary"] for line in (FIX / name).read_text().splitlines()
                       if json.loads(line).get("subtype") == "task_notification")
        assert [e for e in helpers if isinstance(e, HelperText)] == [HelperText(HELPER_ID, summary)]
        assert helpers.index(HelperText(HELPER_ID, summary)) < helpers.index(HelperEnded(HELPER_ID))
        chat = joined(events)
        words = helper_words(name)
        assert words and not any(word in chat for word in words)


def test_claude_main_text_is_unchanged_with_helpers():
    for name in ("claude-helpers.jsonl", "claude-helper-other-model.jsonl"):
        lines = [json.loads(line) for line in (FIX / name).read_text().splitlines()]
        answer = lines[-1]["result"]
        events = run(ClaudeAdapter(), name)
        assert joined(events) == answer.strip()
        assert events[-1] == Finished(answer)


def test_every_line_of_a_helper_is_kept_out_of_the_chat():
    """Text, a block's end and a tool of a line with a parent: never Text, and only our tools by short name."""
    parent = {"parent_tool_use_id": HELPER_ID}
    c = ClaudeAdapter()
    assert c.parse(jl({"type": "stream_event", **parent, "event": {
        "type": "content_block_delta", "delta": {"type": "text_delta", "text": "secret"}}})) == []
    assert c.parse(jl({"type": "stream_event", **parent, "event": {"type": "content_block_stop"}})) == []
    assert c.parse(jl({"type": "assistant", **parent, "message": {"content": [
        {"type": "text", "text": "I measured 40 mm."},
        {"type": "text", "text": "  "},
        {"type": "tool_use", "id": "toolu_x", "name": "mcp__cad__run_design", "input": {}},
        {"type": "tool_use", "id": "toolu_y", "name": "Bash", "input": {"command": "id"}},
        {"type": "tool_use", "id": "toolu_z", "name": "mcp__cad__rm_rf", "input": {}},
        {"type": "tool_use", "id": "toolu_w", "name": "mcp__other__run_design", "input": {}},
        {"type": "tool_use", "id": "toolu_v", "name": ["mcp__cad__run_design"], "input": {}},
    ]}})) == [HelperText(HELPER_ID, "I measured 40 mm."), HelperTool(HELPER_ID, "run_design")]
    assert c.parse(jl({"type": "user", **parent, "message": {"content": [
        {"type": "text", "text": "the task, again"}]}})) == []
    # A parent that is not text is still a helper's line: nothing of it shows.
    for odd in (5, {"id": "x"}, ["x"], True):
        for line in ({"type": "stream_event", "parent_tool_use_id": odd, "event": {
                "type": "content_block_delta", "delta": {"type": "text_delta", "text": "secret"}}},
                     {"type": "assistant", "parent_tool_use_id": odd, "message": {"content": [
                         {"type": "text", "text": "secret"}]}},
                     {"type": "result", "parent_tool_use_id": odd, "is_error": False, "result": "secret"}):
            assert c.parse(jl(line)) == []


def test_a_helper_starts_with_its_task_and_ends_with_its_result():
    c = ClaudeAdapter()
    started = {"type": "system", "subtype": "task_started", "tool_use_id": "toolu_a", "description": "Measure",
               "prompt": "Measure the motor holes."}
    assert c.parse(jl(started)) == [HelperStarted("toolu_a", "Measure the motor holes.")]
    assert c.parse(jl({**started, "prompt": None})) == [HelperStarted("toolu_a", "Measure")]
    assert c.parse(jl({**started, "prompt": 5, "description": None})) == [HelperStarted("toolu_a", "")]
    assert c.parse(jl({**started, "tool_use_id": 7})) == []
    notification = {"type": "system", "subtype": "task_notification", "tool_use_id": "toolu_a", "status": "completed"}
    assert c.parse(jl({**notification, "summary": "Found 40 mm."})) == [
        HelperText("toolu_a", "Found 40 mm."), HelperEnded("toolu_a")]
    for missing in ({}, {"summary": None}, {"summary": "  \n"}, {"summary": ["x"]}):
        assert c.parse(jl({**notification, **missing})) == [HelperEnded("toolu_a")]
    # Any tool result of the run's own: the job ignores ids that are no helper's.
    assert c.parse(jl({"type": "user", "parent_tool_use_id": None, "message": {"content": [
        {"type": "tool_result", "tool_use_id": "toolu_a", "content": "secret"},
        {"type": "tool_result", "tool_use_id": 9, "content": "x"},
        {"type": "text", "text": "x"}]}})) == [HelperEnded("toolu_a")]
    # The helper tool's call itself starts nothing: a call that is refused never runs.
    assert c.parse(jl({"type": "assistant", "parent_tool_use_id": None, "message": {"content": [
        {"type": "tool_use", "id": "toolu_b", "name": "Agent", "input": {"prompt": "x"}}]}})) == []


def test_codex_helper_events_from_the_recorded_run():
    """No Codex run with helpers is recorded yet (Task 1), so no Codex line is taken for a helper's."""
    for name in ("codex-ok.jsonl", "codex-bad-model.jsonl", "codex-reconnecting.jsonl"):
        assert not [e for e in run(CodexAdapter(), name) if isinstance(e, HELPER_EVENTS)]
    assert not (FIX / "codex-helpers.jsonl").exists()
