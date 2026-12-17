# FTC CAD Stage 1 (Thin Slice) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Vlad types a request in a Windows app, Claude or Codex on the Jetson builds the part, it appears in 3D, and Vlad exports a STEP file with the right sizes.

**Architecture:** Three programs. The *engine* (Python, build123d) runs design code on the laptop inside a Windows AppContainer. The *app* (Tauri, React, three.js) shows the model and answers the AI's tool calls. The *server* (Python, FastAPI) on the Jetson runs the two CLIs, gives them only our CAD tools over MCP, and relays those tool calls to the laptop that asked.

**Tech Stack:** Python 3.12, build123d 0.14.0, FastAPI, `mcp` 2.3.0, SQLite, Tauri 2, React 19, TypeScript, three.js 0.187, Rust, vitest, pytest, GitHub Actions (`windows-latest`).

**Spec:** [ftc-cad-design.md](../../../ftc-cad-design.md), approved 2026-12-16. This plan covers stage 1 only. Stages 2 to 4 get their own plans.

## Global Constraints

- All sizes are millimetres. Pin `build123d==0.14.0` and `mcp==2.3.0`. Do not depend on `build123d-mcp`.
- Codex must be 0.177.1 or newer on the Jetson.
- The laptop does all geometry. The server never imports build123d.
- The server's public port listens only on the Tailscale address. The MCP port listens only on `127.0.0.1`.
- Never switch AI model without asking. A failed model ends the job with a reason.
- Never use paid API keys: remove `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`, `OPENAI_API_KEY` and `CODEX_API_KEY` from every CLI's environment.
- The AI gets our CAD tools and nothing else: no shell, no files, no web, no ChatGPT account apps.
- A kept version is never overwritten or deleted.
- User-facing text is short and plain. No stack traces on screen.
- Every commit message ends with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

1. Request text or a project name with quotes, line breaks, accents or emoji: reaches both CLIs and the engine unchanged, including on Windows, where Python pipes do not default to UTF-8. (Tasks 2, 7)
2. AI-written design prints text or loops forever: the engine still answers, or is stopped at the time limit with a clear message. (Tasks 2, 3)
3. Wi-Fi drops while the AI is working: the job waits, then carries on when the laptop returns. (Task 5)
4. Plan usage limit hit mid-job: the job stops, shows the CLI's own message, keeps the draft, and does not try another model. (Tasks 7, 8)
5. Windows user folder with spaces, a trailing dot or accents (`C:\Users\vlad. é\`): designs run and STEP exports land in the chosen place. (Tasks 3, 9)

## What was already tested (2026-12-16, on Vlad's Mac)

Throwaway scripts, Claude Code 2.1.346 with Haiku 5.5 and Codex 0.164.0 with GPT-6 Luna:
- Both CLIs read, wrote and got a picture back through one local MCP server, each identified by its own bearer token. Both survived a 75-second tool call. Both continue a conversation.
- Longer waits, tested later the same day: Claude got its answer after 591 silent seconds with the limits in Task 7 raised, Codex after 400. The full 30 minutes is still to be proven (Task 11).
- With the flags in Task 7, Claude sees exactly our tools. Codex sees ours plus `apply_patch` (blocked by the read-only sandbox), a clock and three empty resource tools.
- **Without the `--disable` list, Codex saw 312 tools, including Vlad's ChatGPT account apps.** Disabling `code_mode_host` breaks all tool use, so leave it on.
- Claude reports a bad model as `"subtype":"success"` with `"is_error":true`. Always check `is_error`.
- The engine makes the test plate correctly. Its first import took 15 seconds, hence the warm spare worker. GLB output is in metres with the root turned to Y-up.

Not tested: anything on Windows or on a Jetson. Tasks 3 and 11 do that.

## File Structure

```
ftc-cad/
  engine/src/ftccad_engine/
    design.py      load and check design source, build parts
    measure.py     sizes, volumes, holes -> Report
    worker.py      one-shot JSON worker process
  server/src/ftccad_server/
    config.py      settings from environment
    store.py       SQLite: laptops, projects, versions, sessions, jobs
    protocol.py    message types shared with the app
    hub.py         connected laptops, tool-call relay
    tools.py       MCP server with the 4 CAD tools
    adapters.py    Claude and Codex command lines and output parsing
    jobs.py        queue, job states, proposals
    app.py         HTTP and WebSocket routes
    launch.py      start and stop a CLI as its own Linux user
    admin.py       command line: add-laptop, remove-laptop, doctor, serve
    design_guide.md, models.json
  app/src/         React UI (lib/, view/, components/)
  app/src-tauri/src/
    sandbox/       locked-down worker launch (mod.rs, windows.rs, dev.rs)
    engine.rs      warm spare, run and export commands
    settings.rs    server address and laptop key
  protocol/fixtures/   one JSON file per message, tested by both sides
  deploy/jetson/       install.sh, run-cli, stop-cli, sudoers, service file
  .github/workflows/ci.yml
```

## Needed from Vlad

- Before Task 3: OK for a private GitHub repo, used to build and test on Windows. **Given 2026-12-16.** Vlad also wants the installers there, under version tags.
- Before Task 11: the Jetson on Vlad's Tailscale network with SSH, and Vlad there to do the two logins.
- Before Task 12: one Windows PC to install on.

---

### Task 1: Design format and measuring

**Files:** Create `engine/pyproject.toml`, `engine/src/ftccad_engine/design.py`, `engine/src/ftccad_engine/measure.py`. Test: `engine/tests/test_design.py`, `engine/tests/test_measure.py`, `engine/tests/designs.py`.

**Interfaces — Produces:**
```python
class DesignError(Exception): kind: Literal["syntax","format","build","empty","invalid"]; message: str; line: int | None
@dataclass
class Design: sizes: dict[str, float]; parts: dict[str, Shape]; connections: list[dict]; poses: dict[str, dict]
def build_design(source: str, sizes: dict[str, float] | None = None) -> Design
def to_compound(design: Design) -> Compound          # children labelled with part names
def measure(design: Design) -> dict                  # Report, below
```
Report (JSON, all mm, rounded to 4 places):
```json
{"sizes":{"width":60.0}, "total_size":[60,40,6],
 "parts":[{"name":"plate","size":[60,40,6],"volume":14164.381,"valid":true}],
 "holes":[{"part":"plate","diameter":5.0,"center":[-20,0,0],"axis":[0,0,1],"depth":6.0}],
 "poses":["start","extended"], "connections":0}
```

A design is one Python file with `SIZES` (name to number), `CONNECTIONS` (list), `POSES` (must contain `start` and `extended`) and `build(s)` returning a dict of part name to shape. `sizes` overrides must name existing `SIZES` keys.

- [ ] **Step 1: Create the git repo `ftc-cad` with the engine package and `designs.py`** holding `PLATE`, the source below, used by every later test:
```python
from build123d import *
SIZES = {"width": 60.0, "depth": 40.0, "thickness": 6.0, "hole": 5.0, "spacing": 40.0}
CONNECTIONS = []
POSES = {"start": {}, "extended": {}}
def build(s):
    plate = Box(s["width"], s["depth"], s["thickness"])
    for x in (-s["spacing"] / 2, s["spacing"] / 2):
        plate -= Pos(x, 0, 0) * Cylinder(s["hole"] / 2, s["thickness"] * 2)
    return {"plate": plate}
```
- [ ] **Step 2: Write failing tests**
```python
def test_plate_report():
    r = measure(build_design(PLATE))
    assert r["total_size"] == [60, 40, 6]
    assert r["parts"][0]["volume"] == pytest.approx(14164.381, abs=0.01)
    assert sorted(h["center"][0] for h in r["holes"]) == [-20, 20]
    assert {h["diameter"] for h in r["holes"]} == {5.0} and {h["depth"] for h in r["holes"]} == {6.0}

def test_size_override(): assert {h["diameter"] for h in measure(build_design(PLATE, {"hole": 9}))["holes"]} == {9.0}
def test_boss_is_not_a_hole():      # plate plus an outward cylinder: still 2 holes
def test_rounded_corner_is_not_a_hole():   # plate with 4 filleted vertical edges and an inside L-corner fillet: still 2 holes
def test_hole_split_in_two_faces():  # re-import the plate from STEP after splitting a hole wall in half: still 1 entry per hole

@pytest.mark.parametrize("source,kind", [
    ("def build(s:", "syntax"), ("x = 1", "format"),
    (PLATE.replace('"extended"', '"other"'), "format"),
    (PLATE.replace('return {"plate": plate}', "return {}"), "empty"),
    (PLATE.replace('s["width"]', 's["wdith"]'), "build"),
])
def test_bad_designs(source, kind):
    with pytest.raises(DesignError) as e: build_design(source)
    assert e.value.kind == kind
def test_build_error_has_line_number():   # the "wdith" case: e.value.line == 6
def test_unknown_override_is_format_error():  # {"nope": 1}
```
- [ ] **Step 3: Run `pytest engine/tests -v`.** Expected: FAIL, module not found.
- [ ] **Step 4: Implement `build_design`, `to_compound` and `measure`.** Finding holes, per part: take cylinder faces; keep those whose normal points toward the axis; group by same radius, axis line (within 0.001 mm) and touching extent; length `L` is the group's extent along the axis; accept as a hole only if `total area / (2πr·L) >= 0.99`; depth is `L`, centre is the midpoint on the axis. This rejects bosses and fillets.
- [ ] **Step 5: Run `pytest engine/tests -v`.** Expected: PASS.
- [ ] **Step 6: Commit** `feat(engine): design format and measuring`.

### Task 2: One-shot engine worker

**Files:** Create `engine/src/ftccad_engine/worker.py`. Test: `engine/tests/test_worker.py`.

**Interfaces — Consumes:** Task 1. **Produces:** `python -m ftccad_engine.worker`, speaking UTF-8 JSON, one line each way:
```
out: {"ready": true}                                        after build123d is imported
in:  {"op":"run","source":str,"sizes":{}|null,"out_dir":str}
in:  {"op":"export_step","source":str,"sizes":{}|null,"path":str}
out: {"ok":true,"report":Report,"glb":"<out_dir>/model.glb"}   or   {"ok":true,"path":str}
out: {"ok":false,"error":{"kind":str,"message":str,"line":int|null}}
```
It handles one request, then exits 0.

- [ ] **Step 1: Write failing tests** that start the real process:
```python
def test_run_writes_glb_and_report()      # report.total_size == [60,40,6]; GLB node names include "plate"
def test_export_step_reopens_with_same_size()   # import_step(path) bounding box == (60, 40, 6)
def test_print_in_design_does_not_break_reply()  # PLATE + 'print("hi")' and os.write(1, b"x") -> reply is still one valid JSON line
def test_unicode_survives()                # part named "plaque é 🤖" comes back unchanged, run with PYTHONIOENCODING=cp1252 set
def test_design_calling_sys_exit_is_build_error()
def test_bad_request_line_returns_error_kind_format()
```
- [ ] **Step 2: Run `pytest engine/tests/test_worker.py -v`.** Expected: FAIL.
- [ ] **Step 3: Implement `main() -> int`.** Before importing anything else, duplicate file descriptor 1 for replies and point descriptor 1 at stderr; open stdin and the reply stream explicitly as UTF-8. Use `export_gltf(..., binary=True, linear_deflection=0.1, angular_deflection=0.3)`.
- [ ] **Step 4: Run the tests.** Expected: PASS.
- [ ] **Step 5: Commit** `feat(engine): one-shot worker process`.

### Task 3: Lock down AI code on Windows

This is the riskiest task. If AppContainer cannot run the engine, stop and report to Vlad. Do not fall back to running it unlocked.

**Files:** Create `app/src-tauri/Cargo.toml`, `app/src-tauri/src/lib.rs`, `app/src-tauri/src/sandbox/{mod.rs,windows.rs,dev.rs}`, `app/scripts/bundle-engine.ps1`, `.github/workflows/ci.yml`. Test: `app/src-tauri/tests/lockdown.rs`.

**Interfaces — Consumes:** Task 2's worker. **Produces:**
```rust
pub struct WorkerCommand { pub python: PathBuf, pub engine_dir: PathBuf, pub project_id: String, pub job_dir: PathBuf }
pub struct Limits { pub memory_bytes: u64, pub wall_time: Duration }   // default 4 GiB, 120 s
pub enum SandboxError { Unavailable(String), Start(String), TimedOut, OutOfMemory, Crashed(Option<i32>) }
pub fn spawn(cmd: &WorkerCommand, limits: Limits) -> Result<LockedWorker, SandboxError>
impl LockedWorker { pub fn wait_ready(&mut self) -> Result<(), SandboxError>;
                    pub fn request(self, json: &str) -> Result<String, SandboxError> }
```
The wall-time clock covers `request`, not warm-up (warm-up has its own 60 s limit).

Approach: one AppContainer profile per project (`FtcCad.<project_id>`) with no capabilities, so no network; read and run access for all app packages on `engine_dir`; full access for that profile on `job_dir` only; `TEMP` and the working folder set to `job_dir`. A Job Object adds kill-on-close, the memory limit and a one-process limit. Replies use inherited pipes. `dev.rs` (Mac and Linux) returns `Unavailable` unless `FTCCAD_DEV_UNSAFE=1`.

- [ ] **Step 1: Write `bundle-engine.ps1`**: download `cpython-3.12.16+20261215-x86_64-pc-windows-msvc-install_only_stripped.tar.gz` from python-build-standalone release `20261215`, check its published SHA-256, install the engine wheel into it, output `app/src-tauri/resources/engine/`.
- [ ] **Step 2: Write failing Windows tests**, each sending a design through `spawn`:
```rust
#[test] fn plate_runs_and_reports_60_40_6()
#[test] fn internet_is_blocked()            // socket to 1.1.1.1:443 and to a listener on 127.0.0.1 -> build error; listener saw nothing
#[test] fn user_files_are_unreadable()      // file in %USERPROFILE% and in another project's job_dir
#[test] fn writing_outside_job_dir_fails()  // %USERPROFILE%, engine_dir
#[test] fn cannot_start_programs()          // subprocess.run(["cmd", "/c", "echo hi"])
#[test] fn endless_loop_times_out()         // while True, limit 5 s -> TimedOut, process gone
#[test] fn memory_hog_is_stopped()          // allocate 6 GiB, limit 1 GiB -> OutOfMemory or a build error; parent unharmed
#[test] fn odd_folder_names_work()          // job_dir under "vlad. é test"
```
- [ ] **Step 3: Write `ci.yml`**: engine and server tests on Ubuntu; engine tests, `bundle-engine.ps1` and `cargo test` on `windows-latest`. Push to the private repo (after Vlad's OK). Expected: lockdown tests FAIL.
- [ ] **Step 4: Implement `windows.rs` and `dev.rs`** with the `windows` crate.
- [ ] **Step 5: Push.** Expected: all 8 lockdown tests PASS on `windows-latest`.
- [ ] **Step 6: Commit** `feat(app): run AI designs in a locked-down Windows process`.

### Task 4: Server storage and laptop keys

**Files:** Create `server/pyproject.toml`, `server/src/ftccad_server/{config.py,store.py,admin.py}`. Test: `server/tests/test_store.py`.

**Interfaces — Produces:**
```python
@dataclass(frozen=True)
class Settings: data_dir: Path; public_host: str; public_port: int = 8787; mcp_port: int = 8788; max_jobs: int = 2; laptop_wait_s: int = 1800
class VersionConflict(Exception): latest: int
class Store:
    def __init__(self, path: Path)
    def add_laptop(self, name: str) -> str                      # returns the key once; only its SHA-256 is stored
    def laptop_for_key(self, key: str) -> str | None            # laptop id
    def remove_laptop(self, name: str) -> bool
    def create_project(self, name: str, kind: Literal["subsystem","robot"]) -> str
    def list_projects(self) -> list[dict]                       # id, name, kind, latest
    def get_version(self, project_id: str, n: int | None = None) -> dict   # n, source, created_at, laptop_id, job_id
    def keep_version(self, project_id: str, base: int, source: str, laptop_id: str, job_id: str | None) -> int
    def save_draft(self, job_id: str, project_id: str, source: str) -> None
    def get_session(self, project_id: str, model: str) -> str | None
    def set_session(self, project_id: str, model: str, session_id: str) -> None
```
New projects start at version 1 with an empty but valid design (`build` returns a 10 mm cube named `start_here`).

- [ ] **Step 1: Write failing tests:** `test_key_is_not_stored_in_plain_text` (search the raw database file), `test_removed_laptop_is_refused`, `test_versions_count_up_and_old_ones_stay`, `test_keep_on_old_base_raises_conflict_and_changes_nothing`, `test_two_threads_keeping_same_base_only_one_wins`, `test_project_name_with_emoji_round_trips`.
- [ ] **Step 2: Run `pytest server/tests/test_store.py -v`.** Expected: FAIL.
- [ ] **Step 3: Implement `Store`** (SQLite, WAL mode, `keep_version` inside `BEGIN IMMEDIATE`) and `ftccad-server add-laptop NAME` / `remove-laptop NAME`.
- [ ] **Step 4: Run the tests.** Expected: PASS.
- [ ] **Step 5: Commit** `feat(server): projects, versions and laptop keys`.

### Task 5: Messages and the laptop relay

**Files:** Create `server/src/ftccad_server/{protocol.py,hub.py}`, `protocol/fixtures/*.json`. Test: `server/tests/test_protocol.py`, `server/tests/test_hub.py`.

**Interfaces — Produces** (pydantic models in `protocol.py`, each with a `type` field):

| Direction | Message |
|---|---|
| app to server | `job.start {project_id, base_version, message, model, effort}` |
| | `job.stop {job_id}` |
| | `tool.result {call_id, ok, report?, pictures?: [{view, png_base64}], error?: {kind, message, line}}` |
| server to app | `job.state {job_id, project_id, state, reason?}`; states: `queued, running, waiting_laptop, done, failed, stopped` |
| | `job.text {job_id, text}` |
| | `tool.call {call_id, job_id, project_id, tool: "run_design"\|"take_pictures", source}` |
| | `job.proposal {job_id, project_id, base_version, source, report}` |
| | `error {message}` |

```python
class LaptopGone(Exception): ...
class Hub:
    async def connect(self, laptop_id: str, send: Callable[[ServerMessage], Awaitable[None]]) -> None
    async def disconnect(self, laptop_id: str) -> None
    async def send(self, laptop_id: str, msg: ServerMessage) -> None      # state and proposals are kept and re-sent on reconnect
    async def call_tool(self, laptop_id: str, job_id: str, project_id: str, tool: str, source: str,
                        on_wait: Callable[[bool], Awaitable[None]]) -> ToolResult   # raises LaptopGone after laptop_wait_s
    def resolve(self, laptop_id: str, result: ToolResult) -> bool         # False if unknown or another laptop's call
```

- [ ] **Step 1: Write one fixture file per message type** and `test_every_fixture_round_trips`.
- [ ] **Step 2: Write failing hub tests:**
```python
async def test_call_goes_to_the_right_laptop()          # two laptops, only one receives it
async def test_drop_mid_call_then_reconnect_resends()   # same call_id sent again; on_wait called True then False; result returned
async def test_gives_up_after_laptop_wait()             # laptop_wait_s=0.1 -> LaptopGone
async def test_other_laptop_cannot_answer()             # resolve returns False, call still pending
async def test_proposal_made_while_offline_arrives_on_reconnect()
async def test_second_connection_from_same_laptop_replaces_first()
```
- [ ] **Step 3: Run `pytest server/tests -v`.** Expected: new tests FAIL.
- [ ] **Step 4: Implement `protocol.py` and `hub.py`.** Tool calls have no time limit while the laptop is connected; the engine has its own.
- [ ] **Step 5: Run the tests.** Expected: PASS.
- [ ] **Step 6: Commit** `feat(server): message types and laptop relay`.

### Task 6: The CAD tools the AI gets

**Files:** Create `server/src/ftccad_server/tools.py`, `server/src/ftccad_server/design_guide.md`. Test: `server/tests/test_tools.py`.

**Interfaces — Consumes:** `Hub.call_tool`. **Produces:**
```python
@dataclass
class JobContext: job_id: str; project_id: str; laptop_id: str; base_source: str; draft: str; verified_source: str | None; report: dict | None; on_wait: Callable
class ToolServer:
    def __init__(self, hub: Hub)
    def open(self, ctx: JobContext) -> str      # one-time bearer token for this job
    def close(self, token: str) -> None
    def asgi_app(self) -> ASGIApp               # serves /mcp
```
Tools: `read_design() -> str`, `write_design(source: str) -> str` (saves the draft, clears `verified_source`), `run_design() -> str` (Report as JSON, or the error with its line; sets `verified_source` on success), `take_pictures() -> list[TextContent | ImageContent]` (views iso, front, top, right).

Use `MCPServer` from `mcp.server.mcpserver` with `streamable_http_app(stateless_http=True, json_response=True)`. A small ASGI wrapper checks the bearer token, answers 401 if unknown, and sets a `ContextVar` that the tools read.

`design_guide.md` tells the AI: the Task 1 format with `PLATE` as the example; mm only; put every useful number in `SIZES`; always `run_design` and check the measured sizes against the request before finishing, and `take_pictures` when shape matters; never make up the size of a real vendor part, say it is missing instead; finish with one or two plain sentences for a student.

- [ ] **Step 1: Write failing tests** using the `mcp` client over HTTP: `test_lists_exactly_four_tools`, `test_wrong_or_closed_token_gets_401`, `test_two_jobs_at_once_see_their_own_design`, `test_run_error_is_returned_as_text_with_line`, `test_write_clears_verified`, `test_pictures_come_back_as_png`.
- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement `tools.py` and write `design_guide.md`.**
- [ ] **Step 4: Run them.** Expected: PASS.
- [ ] **Step 5: Commit** `feat(server): CAD tools for the AI`.

### Task 7: Claude and Codex adapters

**Files:** Create `server/src/ftccad_server/adapters.py`, `server/src/ftccad_server/models.json`, `server/tests/fixtures/cli/` (copy the four files from [stage-1-fixtures](stage-1-fixtures/), recorded from the real CLIs). Test: `server/tests/test_adapters.py`.

**Interfaces — Produces:**
```python
@dataclass
class Text: text: str
@dataclass
class Session: id: str
@dataclass
class Failed: kind: Literal["limit","model","login","other"]; message: str
@dataclass
class Finished: pass
Event = Text | Session | Failed | Finished
class Adapter(Protocol):
    cli: str
    def command(self, model: str, effort: str, session_id: str | None) -> list[str]
    def env(self, job_token: str) -> dict[str, str]     # the complete environment, not additions
    def parse(self, line: str) -> list[Event]
def stdin_text(message: str, guide: str, first: bool) -> bytes   # UTF-8; guide goes before the first message only
def load_models() -> list[Model]                         # cli, id, label
```

Claude command, exactly:
```
claude -p --model M --effort E [--resume SID] --output-format stream-json --verbose --include-partial-messages
  --restricted --tools "" --strict-mcp-config --mcp-config /etc/ftccad/claude-mcp.json --allowedTools mcp__cad --permission-prompts none
```
`claude-mcp.json` is `{"mcpServers":{"cad":{"type":"http","url":"http://127.0.0.1:8788/mcp","headers":{"Authorization":"Bearer ${CAD_JOB_TOKEN}"},"timeout":2000000}}}`. Set `MCP_TOOL_TIMEOUT=2000000` and `CLAUDE_CODE_MCP_TOOL_IDLE_TIMEOUT=2000000`. Without the last two limits raised, Claude gives up after 300 silent seconds (tested 2026-12-16).

Codex command: `codex exec -s read-only OPTS -`, or `codex exec resume SID OPTS -c sandbox_mode=read-only -`, where OPTS is:
```
--json --ignore-user-config --ignore-rules --skip-git-repo-check -m M
-c model_reasoning_effort=E -c approval_policy=never -c web_search=disabled
-c mcp_servers.cad.url="http://127.0.0.1:8788/mcp" -c mcp_servers.cad.bearer_token_env_var="CAD_JOB_TOKEN"
-c mcp_servers.cad.tool_timeout_sec=2000 -c mcp_servers.cad.default_tools_approval_mode="approve" -c mcp_servers.cad.required=true
--disable (each of) shell_tool unified_exec unified_exec_tty shell_snapshot browser_use browser_use_external browser_use_full_cdp_access
  in_app_browser computer_use apps plugins remote_plugin plugin_sharing image_generation multi_agent goals tool_suggest skill_search
  skill_mcp_dependency_install hooks sleep_tool view_image workspace_dependencies in_app_local_automation
```

`models.json`, newest of each line only: `fable`, `opus`, `sonnet`, `haiku` (Claude aliases that follow the latest version; labels Claude Fable 5.2, Opus 5.5, Sonnet 5.5, Haiku 5.5) and `gpt-6.3-astra`, `gpt-6.2-sol`, `gpt-6.1-terra`, `gpt-6-luna`.

- [ ] **Step 1: Write failing tests:**
```python
def test_claude_ok_fixture():   # Session, then Text pieces joining to the recorded answer, then Finished
def test_codex_ok_fixture():    # Session "thread.started" id, Text per agent_message, Finished on turn.completed
def test_bad_model_fixtures():  # both -> Failed(kind="model"); Claude's has subtype "success" and is_error true; no Finished
def test_codex_nested_json_error_is_unwrapped():  # message starts "The 'gpt-9-nope' model is not supported"
@pytest.mark.parametrize("text", ["You've hit your usage limit", "usage limit reached", "rate limit"])
def test_limit_kind(text):      # both adapters -> Failed("limit", text unchanged)
def test_junk_lines_are_ignored():   # "", "not json", {"type":"new_thing"}
def test_env_has_no_paid_keys(monkeypatch):   # set all four names -> absent from env()
def test_codex_turns_off_every_listed_feature(); def test_code_mode_host_is_left_on()
def test_stdin_keeps_quotes_newlines_emoji()
```
- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement both adapters.** `login` is any message mentioning log in, sign in, 401 or authentication.
- [ ] **Step 4: Run them.** Expected: PASS.
- [ ] **Step 5: Commit** `feat(server): Claude and Codex adapters`.

### Task 8: Jobs and the server API

**Files:** Create `server/src/ftccad_server/{jobs.py,app.py}`, `server/tests/fake_cli.py`. Modify `admin.py` (add `serve`). Test: `server/tests/test_jobs.py`, `server/tests/test_api.py`.

**Interfaces — Consumes:** Tasks 4 to 7. **Produces:**
```python
class Jobs:
    async def start(self, laptop_id: str, msg: JobStart) -> str
    async def stop(self, laptop_id: str, job_id: str) -> bool
def create_app(settings: Settings, adapters: dict[str, Adapter], launch: Launcher) -> FastAPI
Launcher = Callable[[str, str, list[str], dict[str, str]], Awaitable[Process]]   # job_id, cli, argv, env
```
Routes, all needing `Authorization: Bearer <laptop key>`: `GET /health`, `GET /models`, `GET /projects`, `POST /projects {name, kind}`, `GET /projects/{id}`, `POST /projects/{id}/versions {base_version, source, job_id}` (409 with `{"latest": n}` on conflict), `WS /ws` (32 MB message limit).

How a job ends:

| CLI result | Draft | Outcome |
|---|---|---|
| ok | unchanged | `done`, no proposal (it was just an answer) |
| ok | changed, `verified_source` is the draft | `job.proposal`, then `done` |
| ok | changed, not verified | server runs it once; then proposal, or `failed` with the design error |
| `Failed` or non-zero exit | any | `failed` with the CLI's message; draft saved if changed |
| `LaptopGone` | any | `failed`, "Laptop was offline for 30 minutes"; draft saved |
| stopped | any | `stopped`; CLI gone within 5 seconds; draft saved if changed |

- [ ] **Step 1: Write `fake_cli.py`**, a script that uses the real MCP endpoint and prints recorded-style output. Modes: `plate`, `answer_only`, `unverified_bad`, `limit`, `hang`.
- [ ] **Step 2: Write failing tests:** one per row of the table, plus `test_third_job_is_queued_and_starts_when_one_ends`, `test_failed_model_is_not_replaced` (exactly one launch), `test_second_message_resumes_session`, `test_server_restart_marks_running_jobs_failed`, `test_every_route_refuses_missing_or_wrong_key`, `test_laptop_cannot_stop_another_laptops_job`, `test_mcp_port_is_loopback_only`.
- [ ] **Step 3: Run them.** Expected: FAIL.
- [ ] **Step 4: Implement `jobs.py`, `app.py` and `serve`**, which runs the public app and the MCP app as two listeners in one process.
- [ ] **Step 5: Run `pytest server/tests -v`.** Expected: PASS, with no plan usage.
- [ ] **Step 6: Commit** `feat(server): job queue and API`.

### Task 9: The app: 3D view and STEP export, no AI yet

**Files:** Create `app/package.json`, `app/src/{main.tsx,App.tsx}`, `app/src/lib/engine.ts`, `app/src/view/{Viewer.ts,ModelView.tsx,pictures.ts}`, `app/src-tauri/src/engine.rs`, `app/src-tauri/tauri.conf.json`. Test: `app/src/view/Viewer.test.ts`, `app/src-tauri/tests/engine.rs`.

**Interfaces — Consumes:** Task 3 `spawn`. **Produces:**
```ts
type EngineError = { kind: string; message: string; line: number | null }
runDesign(projectId: string, source: string, sizes?: Record<string, number>): Promise<{ report: Report; glb: ArrayBuffer }>  // rejects with EngineError
exportStep(projectId: string, source: string, destPath: string): Promise<void>
class Viewer { constructor(canvas: HTMLCanvasElement); load(glb: ArrayBuffer): Promise<THREE.Box3 /* mm, Z up */>; fit(): void; dispose(): void }
takePictures(glb: ArrayBuffer): Promise<{ view: "iso" | "front" | "top" | "right"; png_base64: string }[]>   // 768 x 768
```
`engine.rs` keeps one warm worker ready for the open project (each project has its own lock-down profile) and starts the next as soon as one is used. Exports go to `job_dir` first, then the app copies the file to the chosen place.

- [ ] **Step 1: Write failing tests:** `load` of the plate GLB gives a box of 60 x 40 x 6 along x, y, z (the file is in metres and Y-up, so scale by 1000 and undo the root turn); loading twice leaves one model; Rust `second_run_uses_the_warm_worker`; Rust `export_to_folder_with_accents_and_spaces`; Rust `worker_errors_become_engine_errors` for `TimedOut` ("This design took too long and was stopped.").
- [ ] **Step 2: Run `npm test` and `cargo test`.** Expected: FAIL.
- [ ] **Step 3: Implement.** Screen for this stage: 3D view in the middle, sizes text at the bottom, Export STEP button at the top, empty assistant panel on the right, following the sketch in spec section 6. Neutral dark and light themes from the system setting.
- [ ] **Step 4: Run the tests, then `FTCCAD_DEV_UNSAFE=1 npm run tauri dev`.** Expected: tests PASS; the plate shows, turns with the mouse, and exports a STEP file that the engine re-opens at 60 x 40 x 6.
- [ ] **Step 5: Commit** `feat(app): 3D view and STEP export`.

### Task 10: The app: assistant panel

**Files:** Create `app/src/lib/{protocol.ts,serverClient.ts,toolCalls.ts}`, `app/src/state/session.ts`, `app/src/components/{AssistantPanel.tsx,SettingsDialog.tsx}`, `app/src-tauri/src/settings.rs`. Test: a `.test.ts(x)` next to each.

**Interfaces — Consumes:** Task 5 messages, Task 8 routes, Task 9 `runDesign` and `takePictures`. **Produces:**
```ts
class ServerClient { constructor(opts: { url: string; key: string }); connect(): void; close(): void;
  on(fn: (m: ServerMessage) => void): () => void; send(m: ClientMessage): void; status: "on" | "off" | "bad_key" }
handleToolCall(call: ToolCall, deps): Promise<ToolResult>    // caches the last run by source, so pictures don't run it twice
type SessionState = { project; version; source; job?: { id; state; text; reason? }; proposal?: { source; report; baseVersion } }
```
WebSocket and HTTP go through the Tauri plugins, so the key never sits in web storage; it is saved in Windows Credential Manager through the `keyring` crate. Reconnect waits 1, 2, 4, then at most 15 seconds.

- [ ] **Step 1: Write failing tests:** every file in `protocol/fixtures` parses; `handleToolCall` returns the engine error as `ok:false` instead of throwing; pictures after a run of the same source cause one engine run; reducer tests for keep, undo, failed and stopped; a proposal shows the new model and Undo brings back the old one; a 409 on Keep shows "This project changed on another laptop. Your change was not saved over it." and keeps the proposal open; the Send button is disabled while a job runs; `bad_key` stops reconnecting.
- [ ] **Step 2: Run `npm test`.** Expected: FAIL.
- [ ] **Step 3: Implement.** The panel has a model list (plain labels; ranks come in stage 2), speed (Quick, Normal, Best mapping to `medium`, `high`, `max`, default Normal), chat, Stop, and Keep / Undo. Failure text is the server's `reason` plus "Pick another model or try again."
- [ ] **Step 4: Run tests, then try it against a local `ftccad-server serve` with the fake CLI in `plate` mode.** Expected: typing a message shows the plate and Keep makes version 2.
- [ ] **Step 5: Commit** `feat(app): assistant panel`.

### Task 11: Put the server on the Jetson

**Files:** Create `deploy/jetson/{install.sh,run-cli,stop-cli,ftccad.sudoers,ftccad-server.service,README.md}`. Create `server/src/ftccad_server/launch.py`. Modify `admin.py` (add `doctor`; `serve` uses the real launcher). Test: `server/tests/test_doctor.py`.

**Interfaces — Produces:** `ftccad-server doctor` (exit 0 only if every check passes) and `def sudo_launcher() -> Launcher` in `launch.py`, which runs `sudo -u ftccad-<cli> --preserve-env=CAD_JOB_TOKEN,MCP_TOOL_TIMEOUT,CLAUDE_CODE_MCP_TOOL_IDLE_TIMEOUT /opt/ftccad/bin/run-cli <job_id> <cli> ...`.

Three Linux users with no login password: `ftccad` (server), `ftccad-claude`, `ftccad-codex`. Each CLI starts in an empty folder it cannot write to. The sudoers file allows `ftccad` to run only `run-cli` and `stop-cli` as those two users. `run-cli` records its process id in `/run/ftccad/<job_id>.pid`, then `exec`s the CLI; `stop-cli` ends that process group. The service starts after Tailscale and binds to `tailscale ip -4`.

- [ ] **Step 1: Write failing doctor tests** with stubbed commands: Codex older than 0.177.1 fails; any feature that `codex features list` shows as `true` and that is in neither our disable list nor a written allow-list fails with its name (this catches new features after an update); public host `0.0.0.0` fails; not logged in fails with the exact login command to run.
- [ ] **Step 2: Implement `doctor`, the launcher and the deploy files.** `doctor --live` also sends one small request per CLI on its smallest model, checking that: our tools work, a 6-minute tool call survives, and a request to run a command or read the CLI's own login file gets nothing.
- [ ] **Step 3: Run the tests.** Expected: PASS. **Commit** `feat(deploy): Jetson install and health check`.
- [ ] **Step 4: With Vlad's OK, copy to the Jetson and run `install.sh`.** Show Vlad what it will change first.
- [ ] **Step 5: Vlad does the two logins:** `sudo -u ftccad-claude -i claude` and `sudo -u ftccad-codex -i codex login --device-auth`.
- [ ] **Step 6: Run `ftccad-server doctor --live` on the Jetson.** Expected: all checks pass.
- [ ] **Step 7: Run two jobs at once and record peak memory with `systemd-cgtop`.** If less than 1 GB stays free, set `max_jobs` to 1. Write the number in `deploy/jetson/README.md`.
- [ ] **Step 8: Make one 30-minute tool call with each CLI.** Expected: both still get the answer. If not, the server must send MCP progress messages while it waits.
- [ ] **Step 9: Reboot the Jetson.** Expected: `GET /health` answers from a laptop without anyone logging in.

### Task 12: Windows installer and the real test

**Files:** Modify `app/src-tauri/tauri.conf.json`, `.github/workflows/ci.yml`. Create `docs/stage-1-results.md`.

- [ ] **Step 1: Add an installer build** (NSIS, per-user, no admin rights) to the Windows CI job, uploading the `.exe`. It is unsigned, so Windows will warn once; say so in the README. When a tag `vX.Y.Z` is pushed, the workflow runs all tests, builds the installer, and creates a GitHub Release for that tag with the `.exe` and its SHA-256 attached. It fails if the tag does not match `version` in `tauri.conf.json`, or if any test fails. Only this release job gets `contents: write`. A published tag is never moved or reused; a fix gets a new version.
- [ ] **Step 2: Pin every engine dependency with hashes** in `engine/requirements-windows.lock`, and make `bundle-engine.ps1` install from it, so a release can be rebuilt with the same parts.
- [ ] **Step 3: Push tag `v0.1.0`, download the installer from its GitHub Release onto Vlad's Windows PC**, install it, add the laptop key, and connect.
- [ ] **Step 4: Run the spec's test with Claude, then with Codex:** "Make a 60 x 40 x 6 mm plate with two 5 mm holes 40 mm apart". Export STEP each time and measure it with the engine. Expected both times: 60 x 40 x 6, two 5.0 mm holes, 40.0 mm apart.
- [ ] **Step 5: Run the 8 lockdown tests on that PC.** Expected: PASS.
- [ ] **Step 6: Turn Wi-Fi off for a minute during a job.** Expected: "waiting for laptop", then it finishes.
- [ ] **Step 7: Turn the Jetson off.** Expected: the open model still turns and exports.
- [ ] **Step 8: Record results, timings and anything that failed** in `docs/stage-1-results.md` and commit `docs: stage 1 results`.

---

## Not in stage 1

Ranks in the model list, sliders, click and ask, file import, other export formats, undo history screen, offline sync (stage 2); vendor parts, joints, checks, robot projects, "My FTC test" (stage 3); pairing screen, take over, backup, rank refresh, updates (stage 4). The design format, project kinds, versions and laptop ids already carry what those stages need.
