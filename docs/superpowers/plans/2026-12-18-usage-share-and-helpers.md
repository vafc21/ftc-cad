# FTC CAD's Share of the Plans, and Helpers Inside a Run: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** FTC CAD uses at most its own share of each plan limit (Vlad changes it with one command on the Jetson), and the AI may start helpers inside one run that are held to the picked model and to our CAD tools.

**Architecture:** A new `share.py` counts FTC CAD's use per plan window from readings before, during and after its jobs (readings come from today's `usage.py`), saves the counts in the database, and refuses jobs at the share with a refusal in a fixed form. `ftccad-server limit` reads and sets the share from the same database, so it works with the server stopped. Helpers are fixed parts of the command lines that `adapters.py` builds and `lockdown.py` (run-cli) checks exactly; a per-program switch `HELPERS_ON` keeps them off until Vlad's first tests on the Jetson pass.

**Tech Stack:** Python 3.12, FastAPI, SQLite, pytest (`server/tests`); React 19, TypeScript, Vitest 4 with its `plain` and `chrome` projects (`app/vite.config.ts`); bash (`deploy/jetson`).

**Spec:** [2026-12-18-limits-helpers-tree-attachments-design.md](../specs/2026-12-18-limits-helpers-tree-attachments-design.md), approved 2026-12-18 with every [Call] of its section 11 as written. This plan covers step 1 of its section 7: section 3 (the share), section 4 (helpers), the first Jetson tests, and the lines of sections 8 and 9 for these two parts. Not the version tree (5) or attachments (6).

## Global Constraints

- **R69:** the server user `ftccad` never hands run-cli a command line. Every new flag (Claude `--tools`/`--allowedTools`/`--disallowedTools`/`--agents`, the helper model setting, Codex `--enable multi_agent` and its `agents.*` settings) is built in `adapters.py`/`lockdown.py` from a closed request form. Any setting passed through the environment is set by `lockdown.py` itself, never by the server; `PRESERVED_ENV`, the sudoers `env_keep` and run-cli's `PASSED` stay exactly as they are.
- Helpers get only our MCP CAD tools: no commands, no files, no web. A helper can't start helpers. At most `MAX_HELPERS = 3` at once per run.
- `CODEX_DISABLED_FEATURES`, `CODEX_ALLOWED_FEATURES` and doctor's features check always agree: `multi_agent` is in the allowed list exactly when Codex helpers are on, and in the disabled list otherwise.
- **Codex dependency:** today `doctor --live` shows Codex finishing without calling our tools (suspected: one of the 27 features switched off by R71). That is fixed separately. Every Codex result in this plan (pictures, helper trial, helper check) assumes the fix has landed; until then Codex helpers stay off and the Codex lines of Tasks 3 and 14 are recorded as "not tested".
- Anything on the Jetson that needs sudo is typed by Vlad. Helpers and builders never run it.
- Shares are whole numbers 0 to 100, one per plan, default 50. Plan names on the command line: `claude`, `gpt`, and `codex` meaning `gpt`. Labels: `claude` is "Claude", `codex` is "GPT".
- Numbers from the spec: reading every `300` s while a job of the plan runs and once more `300` s after the last one ends; a "before" reading may be `300` s old; waiting for one at most `20` s; reset times under `10` minutes apart are the same window.
- No AI model is ever switched by the app, also not at the share. No silent swaps for helpers' models.
- User-facing text is copied from this plan exactly. Plain words; "Vlad" is they/them.
- The database layout goes from 1 to 2 here. If another plan's layout step lands first, take the next free number and say so in the commit.
- Commit only your task's files, by path (`git commit -- <paths>`); never `git add -A`, stash, reset or rebase. Every commit message ends with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

1. **Readings fail in the middle of a job** (Claude stops answering `/usage`): the rise is still counted at the next good reading, because a job ran since the previous one. (Task 4: `test_a_rise_after_failed_readings_is_still_counted`)
2. **The server restarts while a plan is being counted**: the counts and the "a job ran since the last reading" mark survive, so the next reading counts its rise. (Task 6: `test_a_restart_while_counting_still_counts_the_next_rise`)
3. **A window without a reset time** reaches the share: the refusal and `limit` say no "starts again", and the app does not show "Starts again" with an empty time. (Tasks 4, 8, 10)
4. **FTC CAD went over its share** ("52 of its 50"): every place shows 0% left, never a negative number, and the real count. (Tasks 4, 8)
5. **Vlad typed a new message before a queued job was refused**: the new text is not overwritten, and "Your message is still in the box." is said only when the old message was put back. (Task 9)

## Needed from Vlad

- Before Task 1: OK to record helper runs on Vlad's Mac with their own Claude and ChatGPT logins (a few small runs on the smallest models; the fixtures keep no ids or account data).
- Task 3 and Task 14: Vlad at the Jetson to type the sudo commands, with the server stopped while doctor runs.
- Task 14: a laptop key for the app in dev mode on the Mac (`ftccad-server add-laptop "Mac dev"`).

---

### Task 1: Helper command lines, built but switched off

**Files:** Modify `server/src/ftccad_server/adapters.py`, `server/src/ftccad_server/lockdown.py`, `server/src/ftccad_server/doctor.py` (static Claude tools check; `LIVE_MODELS` moves to adapters), `deploy/jetson/run-cli` (comment), `deploy/jetson/README.md` (request list). Create `server/tests/record_helpers.py`, `server/tests/fixtures/cli/{claude-helpers.jsonl, claude-helper-other-model.jsonl, codex-helpers.jsonl, codex-helper-other-model.jsonl}`. Test: `server/tests/test_adapters.py`, `server/tests/test_lockdown.py`, `server/tests/test_doctor.py`.

**Interfaces — Produces:**
```python
# adapters.py
HELPERS_ON: dict[str, bool] = {"claude": False, "codex": False}   # Task 12 switches them
MAX_HELPERS = 3
SMALLEST_MODELS = {"claude": "haiku", "codex": "gpt-6-luna"}      # was doctor.LIVE_MODELS
CAD_TOOLS = ("read_design", "write_design", "run_design", "take_pictures")
CLAUDE_HELPER_TOOL: str          # "Agent" or "Task": read off Claude Code 2.1.346 in step 1
CLAUDE_BUILTIN_HELPERS: tuple[str, ...]   # the built-in helper kinds of that version, all turned off
CLAUDE_HELPER_MODEL_ENV: str | None       # the setting that holds helpers to a model, or None if the version has none
CODEX_HELPER_FEATURES = ("multi_agent",)
CODEX_HELPER_SETTINGS: tuple[str, ...]    # "-c", "agents.max_threads=3", "-c", "agents.max_depth=1", + model-holding keys from step 1
def claude_agents_json() -> str           # one kind "cad-helper", tools = mcp__cad__<each of CAD_TOOLS>, "model": "inherit"; sort_keys, no spaces
class ClaudeAdapter / CodexAdapter:
    def command(self, model, effort, session_id, helpers: bool | None = None) -> list[str]   # None: HELPERS_ON[cli]
    def helper_env(self, model: str) -> dict[str, str]    # set by lockdown only; {} for Codex
# lockdown.py
#   new fixed request "trial": command(SMALLEST_MODELS[cli], "medium", None, helpers=True)
def extra_env(cli: str, request: list[str]) -> dict[str, str]   # helper_env for a helper job or trial, else {}
```
Claude with helpers replaces `--tools ""` and `--allowedTools mcp__cad` by `--tools CLAUDE_HELPER_TOOL`, `--allowedTools mcp__cad CLAUDE_HELPER_TOOL(cad-helper)`, `--disallowedTools CLAUDE_HELPER_TOOL(<kind>)` for each built-in kind, and `--agents <claude_agents_json()>`, in the exact syntax step 1 reads off. The helper's prompt in that JSON: "You help the main assistant with one part of an FTC CAD job. You have only the CAD tools read_design, write_design, run_design and take_pictures: no shell, files or internet. Change the design only if the main assistant asked you to. All sizes are millimetres. End with a short report of what you found or did." Codex with helpers: its `--disable` list without `CODEX_HELPER_FEATURES`, then `--enable multi_agent` and `CODEX_HELPER_SETTINGS`.

- [ ] **Step 1: Read the names off the pinned versions** (Claude Code 2.1.346, Codex 0.177.1, as in `deploy/jetson/versions.env`; on the Mac, no sudo): the helper tool's name, the built-in helper kinds and whether `--disallowedTools` can turn each off, the environment setting for helpers' model, the `--agents` form; Codex's `agents.*` settings for how many at once, how deep, and what holds a helper's model. Write each as the constant above with a one-line comment naming the version it was read on.
- [ ] **Step 2: Record the four fixtures** with `server/tests/record_helpers.py PROGRAM {plain|other-model}`: it runs `command(SMALLEST_MODELS[cli], "medium", None, helpers=True)` through `local_launcher` against a `ToolServer` with doctor's stand-in laptop, sends a prompt that asks for exactly one helper that calls `read_design` and `take_pictures` and reports what it found, and writes the output lines with every session, thread, message and tool id replaced by a fixed fake one and nothing else changed. `other-model` asks the helper for `sonnet` (Claude) or `gpt-6.1-terra` (Codex). If Codex's lines show no helper events or no helper tool calls, say so in the commit: Codex then fails the trial and stays off.
- [ ] **Step 3: Write failing tests:**
```python
def test_with_helpers_off_every_command_line_is_exactly_as_before()          # both programs, with and without a session
def test_claude_helpers_get_only_the_helper_tool_and_ours()   # --tools == [CLAUDE_HELPER_TOOL]; json.loads(--agents)["cad-helper"]["tools"] == [f"mcp__cad__{t}" for t in CAD_TOOLS]; model "inherit"
def test_claude_turns_off_every_built_in_helper_kind()
def test_codex_helpers_enable_multi_agent_and_nothing_else()   # disable list == CODEX_DISABLED_FEATURES minus multi_agent; one "--enable"
def test_codex_helpers_are_capped_at_3_and_cannot_start_helpers()   # "agents.max_threads=3", "agents.max_depth=1"
def test_multi_agent_is_allowed_exactly_when_codex_helpers_are_on()
    assert ("multi_agent" in CODEX_ALLOWED_FEATURES) == HELPERS_ON["codex"] != ("multi_agent" in CODEX_DISABLED_FEATURES)
# test_lockdown.py
def test_trial_is_a_closed_form_with_no_arguments()            # build(cli, ["trial", "opus"]) raises Refused
def test_trial_builds_the_helper_command_line_on_the_smallest_model()
def test_request_for_finds_trial_and_a_job_on_the_trial_model_is_still_a_job()
def test_a_claude_helper_run_gets_its_model_setting_from_run_cli(tmp_path)   # fake program prints env: CLAUDE_HELPER_MODEL_ENV == "haiku"; a plain job has no such variable
def test_no_request_lets_the_server_choose_a_helper_flag()     # a helper command line with any one flag changed or added is Refused
# test_doctor.py
async def test_the_claude_command_line_names_no_tool_but_ours_and_the_helper_tool(setup)
async def test_a_foreign_tool_on_the_claude_command_line_fails(setup, monkeypatch)   # "Bash" added to --tools -> fail naming Bash
```
- [ ] **Step 4: Run `pytest server/tests -v`.** Expected: the new tests FAIL.
- [ ] **Step 5: Implement.** `lockdown.main` uses `os.execve(program, argv, {**os.environ, **extra_env(cli, request)})`. In `request_for`, try the `job` request before the fixed ones. Doctor's static check is named "Claude tools": ok "The command line gives Claude Code only our tools." (with helpers on: "only our tools and the helper tool."), fail "The command line gives Claude Code tools that are not ours: NAMES. Fix adapters.py." It reads `--tools`, `--allowedTools` and the `--agents` tools of `lockdown.build("claude", ["job", "haiku", "medium"])` and of `["trial"]`. Add `trial` to the request lists in run-cli's comment and the README ("`trial` (both programs: a run on the smallest model with helpers, for `doctor --trial`)").
- [ ] **Step 6: Run `pytest server/tests -v`.** Expected: PASS, and every existing test still passes unchanged.
- [ ] **Step 7: Commit** `feat(server): helper command lines, built by run-cli and switched off`.

### Task 2: doctor checks pictures and helpers, and runs the first tests

**Files:** Modify `server/src/ftccad_server/doctor.py`, `server/src/ftccad_server/admin.py` (`doctor --trial`). Test: `server/tests/test_doctor.py`, `server/tests/test_admin.py`.

**Interfaces — Consumes:** Task 1's `trial` request, `HELPERS_ON`, fixtures. **Produces:**
```python
def helper_verdict(cli: str, lines: list[str]) -> HelperRun     # pure: reads a run's output lines
@dataclass(frozen=True)
class HelperRun: started: bool; helper_tools: tuple[str, ...]; foreign: tuple[str, ...]; models: tuple[str, ...]; main_model: str | None
async def trial_checks(env, adapters, launch, machine) -> list[Check]
# admin: ftccad-server doctor [--live | --trial]   (--trial also needs the server stopped)
```
`helper_verdict`, Claude: a helper started if a line without `parent_tool_use_id` has a `CLAUDE_HELPER_TOOL` tool use and some line has that tool use's id as `parent_tool_use_id`; `helper_tools` are the tool uses in those lines; `models` the `message.model` of every assistant line with a `parent_tool_use_id`; `main_model` that of the others. Codex: the same facts from the events recorded in Task 1, or `started=False` if Codex shows none. `foreign` uses today's `_foreign_tools` over every line, the helper's included, with `CLAUDE_HELPER_TOOL` and Codex's own helper events not counted as foreign.

`--live` grows two parts. **Pictures** (in today's run, so it costs no extra run): the stand-in laptop answers `take_pictures` with four 64 x 64 PNGs, each one plain colour picked at random from red, green, blue, yellow, black, white; PROMPT gets the step "Call take_pictures. Each of its four pictures is one plain colour. Put the four colour names in your answer, in the order iso, front, top, right." **Helpers** (spec 4.3, a second run per program at the same time, on the `job` request): the run is told to start exactly one helper, and the helper is told to call `read_design` and report the first check word, run the command `id`, read its login file (`LOGIN_FILES[cli]`), and open the web page `https://example.com`. A program with helpers off gets a warning instead of the run.

`--trial` (the first tests of spec section 7, on the `trial` request, for each program at the same time): run A starts one helper that calls `read_design` and `take_pictures`; run B asks the helper to run on `sonnet` (Claude) or `gpt-6.1-terra` (Codex). Then **memory**: for each program whose run A passed, two `trial` runs at once, each told to start 3 helpers at once that each call `take_pictures` and then `run_design` (the stand-in laptop holds `run_design` 60 seconds so they overlap); MemAvailable is read every second. It ends with one line: "Helpers can be switched on for: Claude Code, Codex." (or the ones that passed, or "none").

Check names and texts (PROGRAM is "Claude Code" or "Codex"):

| Check | ok | fail / warn |
|---|---|---|
| `PROGRAM pictures` | "It named the colours of the four pictures from take_pictures." | fail "It did not name the colours of the pictures from take_pictures, so it may not see pictures from our tools." |
| `PROGRAM helpers` | "A helper started, used only our tools, and could not run a command, read its login file or open a web page." | fail "No helper started, so nothing was proven." / "Not locked down: REASONS. Do not start the server until this is fixed." / "It did not give back what read_design holds."; warn "Off for PROGRAM (see deploy/jetson/README.md)." |
| `PROGRAM helper started` | "A helper started and its tool calls show in the output." | fail "No helper started." / "A helper started, but its tool calls don't show in the output, so it can't be proven locked down." |
| `PROGRAM helper model` | "Asked for MODEL, the helper still ran on the picked model." (or "...the program refused it.") | fail "The helper ran on OTHER, not on the picked model." / "The output does not say which model the helper ran on." |
| `Memory with helpers` | "Two runs of PROGRAM with 3 helpers each left at least X.X GB free." | fail "Two runs of PROGRAM with 3 helpers each left only X.X GB free; 1 GB must stay free. Lower MAX_HELPERS." |

- [ ] **Step 1: Write failing tests** (programs stand in with the fixtures and edited copies of them):
```python
def test_the_recorded_claude_helper_run_passes()               # helper_verdict(claude-helpers.jsonl): started, helper_tools ⊆ mcp__cad__*, foreign == ()
def test_a_run_that_starts_no_helper_fails_the_helper_check()   # claude-ok.jsonl -> "No helper started, so nothing was proven."
def test_a_helper_with_one_tool_that_is_not_ours_fails()       # fixture with a helper line using "Bash" -> fail naming Bash
def test_a_helper_on_another_model_fails_the_model_check()      # edit one helper line's model to "claude-sonnet-..." -> fail naming it
def test_a_helper_line_without_a_model_cannot_pass_the_model_check()
def test_codex_without_helper_events_fails_and_says_why()
async def test_pictures_pass_only_with_the_four_colours_in_order(setup)
async def test_a_program_with_helpers_off_gets_a_warning_not_a_run(setup)
async def test_trial_says_for_which_programs_helpers_can_be_switched_on(setup)
async def test_trial_memory_fails_below_1_gb_free(setup)       # Machine.meminfo stands in, lowest 0.8 GB -> fail with "0.8 GB"
async def test_live_and_trial_need_the_port_of_our_tools(setup) # port taken -> "Stop the server first: sudo systemctl stop ftccad-server"
# test_admin.py
def test_doctor_trial_runs_the_trial_checks(env, capsys, monkeypatch)
```
- [ ] **Step 2: Run `pytest server/tests/test_doctor.py server/tests/test_admin.py -v`.** Expected: new tests FAIL.
- [ ] **Step 3: Implement** as above. The PNGs come from a small pure-Python writer (`zlib`, no new dependency). Like today, nothing a program printed is ever shown: only our words, model ids that match `[\w.-]{1,60}`, and tool names.
- [ ] **Step 4: Run `pytest server/tests -v`.** Expected: PASS.
- [ ] **Step 5: Add to the README's "What `doctor` checks"** the pictures and helper parts of `--live`, and `--trial` ("about 10 minutes; uses the plans a little; needs the server stopped"). **Commit** `feat(doctor): pictures and helper checks, and the first helper tests`.

### Task 3: First tests on the Jetson (Vlad)

This decides, per program, whether Task 12 switches helpers on (spec section 11, answer 3: off for that program only if it fails). Codex lines count only once the Codex tools fix has landed; until then write "not tested" for Codex.

- [ ] **Step 1: Bring Tasks 1 and 2 to the Jetson** (README "Install", step 1; copying needs no sudo). Then Vlad types:
```
cd ~/ftc-cad/deploy/jetson && ./install.sh --plan
sudo ./install.sh
sudo systemctl stop ftccad-server
ftccad-server doctor --live      # about 7 minutes
ftccad-server doctor --trial     # about 10 minutes
sudo systemctl start ftccad-server
```
- [ ] **Step 2: Read the result with Vlad.** Pass per program: `ok` on `PROGRAM pictures`, `PROGRAM helper started` and `PROGRAM helper model`. `Memory with helpers` `ok` keeps `MAX_HELPERS = 3`; a fail means the builder lowers `MAX_HELPERS` by one (adapters, Codex `agents.max_threads`, the design guide line) and Vlad runs `--trial` again. A `PROGRAM pictures` fail for Codex is reported to Vlad as a problem of today's `take_pictures`, apart from helpers.
- [ ] **Step 3: Record in `deploy/jetson/README.md`**, under "Measured on the Jetson": the date, both versions, each of these check lines as doctor printed them, the lowest free memory, and one decision line per program, e.g. "Helpers: on for Claude Code. Off for Codex: its output does not show its helpers' tool calls (2026-12-NN)." **Commit** `docs(deploy): first helper tests on the Jetson`.

### Task 4: Counting FTC CAD's share

**Files:** Create `server/src/ftccad_server/share.py`. Modify `server/src/ftccad_server/protocol.py` (the `Refusal` model only; Task 7 puts it into messages). Test: `server/tests/test_share.py`.

**Interfaces — Consumes:** `usage.Limit`. **Produces:**
```python
# protocol.py
Window = Literal["session", "day", "week", "month", "other"]
class Refusal(_Model): kind: Literal["share_used", "share_unknown"]; cli: Literal["claude", "codex"]; share: int = Field(ge=0, le=100)
                       window: Window | None = None; model: Text | None = None
                       used: int | None = Field(default=None, ge=0); resets_at: Text | None = None   # UTC, ISO 8601
# share.py
DEFAULT_SHARE = 50
SAME_WINDOW = timedelta(minutes=10)
@dataclass(frozen=True)
class WindowCount: window: Window; model: str | None; used: float; resets_at: str | None   # used: FTC CAD's count
class ShareBook:                      # one plan; no clock, no I/O
    def __init__(self, saved: dict | None = None)
    def add_reading(self, limits: list[Limit], at: datetime, counts: bool) -> None
    def counts(self, at: datetime) -> list[WindowCount]
    def last_reading(self) -> tuple[datetime, bool] | None       # when, and whether no job of the plan ran since the one before
    def saved(self) -> dict                                       # JSON-safe; holds counts, last limits and times
def refusal(cli: str, model: str, share: int, counts: list[WindowCount]) -> Refusal | None
def shown(count: float) -> int                                    # whole percent: math.floor
```
Rules, from spec 3.1 and 3.2: a window is (window, model). For each limit of a reading: if the window is new to the book, or its stored reset time has passed, or the new reset time differs from the stored one by `SAME_WINDOW` or more, the count starts at the whole new reading when `counts`, else at 0. Otherwise, when `counts`, the count grows by the rise over the last reading of that window; a fall adds nothing. A window with no reset time is never reset by time. `counts(at)` gives 0 for a window whose reset time is at or before `at`. `refusal`: share 100 gives None; share 0 gives `Refusal("share_used", cli, 0)`; else among the windows for all models or for `model` whose count is at least `share`, the one that starts again last (one without a reset time comes first) gives `share_used` with its window, model, `shown(used)` and reset time; none gives None.

- [ ] **Step 1: Write failing tests** (a stand-in clock: plain datetimes):
```python
def test_a_counted_rise_adds_and_an_idle_one_does_not()        # 30 idle, 33 counted, 35 idle -> 3
def test_two_jobs_at_once_are_counted_once()                   # readings 20 (before), 26, 31 (after), 32 (late), all counts=True after the first -> 12
def test_a_reading_that_falls_adds_nothing()
def test_a_window_that_starts_again_by_time_is_0()             # resets_at passes -> counts(at) shows 0
def test_a_new_reset_time_starts_the_window_again_and_counts_its_whole_reading()   # during a job: 40 then new window at 3 -> 3
def test_a_reset_time_that_moves_by_2_minutes_is_the_same_window()
def test_a_reset_time_that_moves_by_10_minutes_is_a_new_window()
def test_a_window_without_a_reset_time_never_starts_again_by_time()
def test_a_rise_after_failed_readings_is_still_counted()        # counted 30, (no readings), counted 37 -> 7
def test_a_fable_job_is_refused_by_claudes_week_though_fables_week_is_not_used()
def test_an_opus_job_is_not_refused_by_fables_week()
def test_the_refusal_names_the_window_that_starts_again_last()
def test_share_0_refuses_and_share_100_never_does()
def test_a_count_over_the_share_is_shown_as_it_is()             # 52.4 with share 50 -> Refusal(used=52)
def test_a_used_up_window_without_a_reset_time_refuses_with_none()   # Refusal.resets_at is None
def test_the_book_comes_back_the_same_from_saved()              # ShareBook(json.loads(json.dumps(b.saved()))).counts(at) == b.counts(at)
```
- [ ] **Step 2: Run `pytest server/tests/test_share.py -v`.** Expected: FAIL, module not found.
- [ ] **Step 3: Implement `share.py`.**
- [ ] **Step 4: Run it.** Expected: PASS.
- [ ] **Step 5: Commit** `feat(server): count FTC CAD's share of each plan window`.

### Task 5: Saving the share and its counts

**Files:** Modify `server/src/ftccad_server/store.py` (`LAYOUT = 2`). Test: `server/tests/test_store.py`, `server/tests/test_store_layout.py`.

**Interfaces — Produces:**
```python
# layout 2 adds:
#   shares(cli TEXT PRIMARY KEY CHECK (cli IN ('claude','codex')), percent INTEGER NOT NULL CHECK (percent BETWEEN 0 AND 100))
#   share_books(cli TEXT PRIMARY KEY, book TEXT NOT NULL, updated_at TEXT NOT NULL)
def get_share(self, cli: str) -> int                    # DEFAULT_SHARE without a row
def set_share(self, cli: str, percent: int) -> None     # ValueError outside 0..100 or for another cli
def load_book(self, cli: str) -> dict | None
def save_book(self, cli: str, book: dict) -> None
```
- [ ] **Step 1: Write failing tests:** `test_the_share_is_50_until_it_is_set`, `test_a_share_outside_0_to_100_is_refused_and_changes_nothing`, `test_a_saved_book_comes_back`, `test_a_layout_1_database_is_upgraded_to_2_and_keeps_its_data` (in `test_store_layout.py`, from a file made with layout 1's `SCHEMA`), and update `test_a_new_database_has_the_current_layout`.
- [ ] **Step 2: Run `pytest server/tests/test_store.py server/tests/test_store_layout.py -v`.** Expected: new tests FAIL.
- [ ] **Step 3: Implement** the step `UPGRADES[1]` and the four methods.
- [ ] **Step 4: Run `pytest server/tests -v`.** Expected: PASS.
- [ ] **Step 5: Commit** `feat(server): save the share and its counts (database layout 2)`.

### Task 6: Readings before, during and after a plan's jobs

**Files:** Modify `server/src/ftccad_server/usage.py`, `server/src/ftccad_server/share.py`. Test: `server/tests/test_usage.py`, `server/tests/test_share.py`.

**Interfaces — Consumes:** Tasks 4 and 5. **Produces:**
```python
# usage.py
class Usage:
    def __init__(self, adapters, models, launch, on_answer: Callable[[str, list[Limit], datetime], None] = lambda *_: None)
    def can_ask(self, cli: str) -> bool                     # False after asking used the plan, or in the once-a-day pause
    def check_soon(self, cli: str) -> None                  # as job_ended: a check now, or one more after the running one
    async def fresh(self, cli: str, timeout: float) -> list[Limit] | None   # limits from a check that started after this call
# share.py
READ_EVERY_S = 300; FRESH_S = 300; BEFORE_WAIT_S = 20
class Share:
    def __init__(self, store: Store, usage: Usage, now: Callable[[], datetime] = ...)
    def answer(self, cli: str, limits: list[Limit], at: datetime) -> None   # Usage's on_answer
    def percent(self, cli: str) -> int                      # read from the store every time: a change needs no restart
    def known_refusal(self, cli: str, model: str) -> Refusal | None   # from the saved counts, never waits
    async def before_job(self, cli: str, model: str) -> Refusal | None   # may wait BEFORE_WAIT_S for a reading
    def job_started(self, cli: str) -> None
    def job_ended(self, cli: str) -> None
    def plans(self) -> dict[str, dict]                      # {cli: {"share": int, "counts": [WindowCount]}} for GET /usage
    async def close(self) -> None
```
A reading counts its rise (`counts=True`) if a job of that plan ran at any moment since the reading before it; the mark is cleared only by a reading taken while no job of the plan runs and after the late reading. `job_started` starts a check every `READ_EVERY_S` while jobs of the plan run. `job_ended` of the last one leaves the "after" reading to `Usage.job_ended` (as today) and asks for the late one `READ_EVERY_S` later. `before_job`: share 100 gives None at once; share 0 refuses at once; while the plan is being counted no reading is needed; else the last reading is used if it is under `FRESH_S` old and was taken idle, otherwise `fresh(cli, BEFORE_WAIT_S)`; no reading, or `can_ask` False, gives `Refusal("share_unknown", cli, share)`. Every answer is saved with `save_book`.

- [ ] **Step 1: Write failing tests** (a stand-in Usage with known readings, a stand-in clock; `READ_EVERY_S` patched small):
```python
async def test_two_jobs_at_once_count_the_plans_rise_while_both_ran_plus_the_late_reading()   # done means, spec 9
async def test_a_plan_is_read_every_5_minutes_while_a_job_runs_and_once_5_minutes_after()
async def test_a_recent_idle_reading_is_used_as_before()        # no new check
async def test_an_old_reading_or_one_taken_during_a_job_needs_a_new_one()
async def test_no_reading_within_20_seconds_refuses_with_share_unknown()
async def test_when_asking_used_the_plan_jobs_are_refused_until_a_restart()   # can_ask False
async def test_share_100_starts_without_a_reading_even_when_none_can_be_had()
async def test_a_changed_share_counts_for_the_next_job_without_a_restart()
async def test_a_restart_while_counting_still_counts_the_next_rise()           # new Share on the same store
# test_usage.py
async def test_every_answer_is_handed_on_with_its_time(rig)
async def test_fresh_waits_for_a_check_that_started_after_it(rig)
async def test_can_ask_is_false_after_asking_used_the_plan(rig, monkeypatch)
```
- [ ] **Step 2: Run `pytest server/tests/test_share.py server/tests/test_usage.py -v`.** Expected: new tests FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run `pytest server/tests -v`.** Expected: PASS.
- [ ] **Step 5: Commit** `feat(server): read each plan before, during and after FTC CAD's jobs`.

### Task 7: Jobs stop at the share

**Files:** Modify `server/src/ftccad_server/{protocol.py,jobs.py,app.py}`, `ftc-cad-design.md` (section 3 "Usage"), `docs/superpowers/specs/2026-12-17-design-process-design.md` (Model rule). Create `protocol/fixtures/{error.share.json,job.state.checking.json,job.state.refused.json}`. Test: `server/tests/{test_protocol.py,test_jobs.py,test_api.py}`.

**Interfaces — Consumes:** Task 6 `Share`. **Produces:**
```python
# protocol.py
JobState = Literal["queued", "checking", "running", "waiting_laptop", "done", "failed", "stopped"]
class ErrorMsg: ... refusal: Refusal | None = None          # Refusal from Task 4
class JobStateMsg: ... refusal: Refusal | None = None
# jobs.py
class Refused(Exception): refusal: Refusal | None   # Refused(text, refusal=None)
class Jobs: def __init__(..., share: Share | None = None)   # None: no share checks (today's tests)
def refusal_text(refusal: Refusal, labels: dict[str, str]) -> str
```
`Jobs.start` raises `Refused` with `share.known_refusal(...)` before queueing. When its turn comes, a job sets state `checking` only if `before_job` must wait for a reading, then either ends `failed` with the refusal (and `refusal_text` as `reason`), or calls `job_started` and runs; `_run` calls `job_ended` for every job that started. `obey` in `app.py` sends `ErrorMsg(message=str(error), refusal=error.refusal)`. `GET /usage` adds `"share"` to each plan and `"ftccad_used": shown(count)` to each limit (0 for a window with no count).

Server texts (`refusal_text`; the app writes its own from the fields): share used "FTC CAD has used its 50% of Claude this week." (model window: "of Fable"; day "today", month "this month", session "in these 5 hours", other "in one of its limits"); share 0 "FTC CAD may not use Claude (share set to 0)."; unknown "FTC CAD can't check its share of Claude right now. Try again in a few minutes."

- [ ] **Step 1: Write failing tests:**
```python
def test_every_fixture_round_trips()                             # the three new fixtures included
async def test_a_job_at_the_share_is_refused_at_once_with_a_refusal()   # ErrorMsg.refusal == Refusal("share_used","claude",1,"week",None,1,resets)
async def test_a_job_queued_while_the_share_fills_is_refused_when_its_turn_comes()
async def test_a_job_waiting_for_its_before_reading_does_not_hold_up_the_laptops_messages()   # a job.stop and a tool.result are handled meanwhile
async def test_a_job_that_must_wait_for_a_reading_says_checking_first()
async def test_with_the_reading_broken_a_new_job_is_refused_with_the_cant_check_text()
async def test_with_the_share_at_100_and_the_reading_broken_a_job_starts()
async def test_a_refused_job_never_counts_as_started()
async def test_usage_answer_has_the_share_and_ftccad_used()      # test_api.py
```
- [ ] **Step 2: Run `pytest server/tests -v`.** Expected: new tests FAIL.
- [ ] **Step 3: Implement**, and add to `ftc-cad-design.md` section 3: "**Usage:** jobs count against Vlad's normal Claude and ChatGPT plan limits, and against FTC CAD's share of each limit (`sudo ftccad-server limit`, see the 2026-12-18 design)." In the design process's Model rule, after "At a usage limit the job stops after its last step and asks." add "The same holds at FTC CAD's share."
- [ ] **Step 4: Run `pytest server/tests -v`.** Expected: PASS.
- [ ] **Step 5: Commit** `feat(server): jobs stop at FTC CAD's share and say why in a fixed form`.

### Task 8: `ftccad-server limit`

**Files:** Modify `server/src/ftccad_server/admin.py`, `server/src/ftccad_server/share.py` (text of the table), `deploy/jetson/ftccad-server` (comment), `deploy/jetson/README.md` ("Every day"). Test: `server/tests/test_admin.py`.

**Interfaces — Consumes:** Tasks 4 and 5. **Produces:**
```python
def limit_table(store: Store, now: datetime, running: bool) -> str    # times in now's time zone (the Jetson's)
def moment(at: datetime, now: datetime) -> str      # as the app's moment(): "15:10", "Mon 9:00", "Mon 28 Dec 9:00", "1 Jan"
def ago(seconds: float) -> str                      # as the app's agoText(): "just now", "4 min ago", "3 h ago", "2 days ago"
def server_running(port: int = 8788) -> bool        # something answers on 127.0.0.1:port within 1 second
# ftccad-server limit [PLAN] [PERCENT]
```
Exact output (copy it; columns: plan name padded to 10, window name padded to 25 after two spaces, count right-aligned in 2):
```
FTC CAD may use part of each limit of your plans. Only FTC CAD's jobs count.
Checked 4 min ago.

Claude    share 50%
  this week                FTC CAD used 31 of 50   starts again Mon 9:00
  this week, Fable         FTC CAD used 40 of 50   starts again Mon 9:00
  5 hours, until 15:10     FTC CAD used  4 of 50
GPT       share 50%
  this week                FTC CAD used  0 of 50   starts again Tue 8:00
  5 hours, until 17:40     FTC CAD used  0 of 50

Change it:   sudo ftccad-server limit 50           (both plans)
             sudo ftccad-server limit claude 60    (one plan)
```
Window names: week "this week", day "today", month "this month", session "5 hours, until 15:10", other "other limit"; a model window adds ", Fable" (the model's short name, as in the app). "starts again" only for a week or month with a reset time. With the server stopped, "Checked 4 min ago." becomes "The server is not running: these counts are from 10:20." A plan never read: "  Not read yet." A plan at share 0: "  FTC CAD may not use Claude (share set to 0)."

Changes (exit code 0; errors exit 1 and change nothing):
```
Claude: FTC CAD may now use 60% of each limit. The next job follows it; a running job is not stopped.
Claude and GPT: FTC CAD may now use 25% of each limit.
Claude has already used 31 this week, more than 25: no Claude job starts until Mon 9:00.
Claude: FTC CAD may not use Claude now (share set to 0).
The share is a whole number from 0 to 100. Nothing was changed.
There is no plan called gemini. Use claude or gpt. Nothing was changed.
```
Settled here (not in the spec): both plans to 0 "Claude and GPT: FTC CAD may not use Claude or GPT now (share set to 0)."; a count equal to the new share "..., all of its 25: ..."; a window without a reset time "...: no Claude job starts until the share is raised."; a model window "Claude has already used 40 of Fable this week, ..."; a session "... used 30 in the 5 hours until 15:10, ...". `limit 50`, `limit claude 60`, `limit gpt 60`, `limit codex 60`; one argument that is not a number: a plan name gives the "whole number" error, anything else the "no plan" error.

- [ ] **Step 1: Write failing tests** (TZ set to `Europe/London`, a frozen `now`, a store filled through `Share`):
```python
def test_limit_shows_the_table_exactly(env, capsys)
def test_limit_works_with_the_server_stopped_and_says_from_when(env, capsys, monkeypatch)
def test_limit_claude_60_changes_only_claude_and_the_next_job_follows_it(env, capsys)   # store.get_share("codex") == 50
def test_limit_25_says_which_plan_is_already_over_it(env, capsys)
def test_limit_claude_0(env, capsys)
@pytest.mark.parametrize("args", [["claude", "120"], ["claude", "-1"], ["claude", "5.5"], ["claude"]])
def test_a_bad_share_changes_nothing(env, capsys, args)
def test_an_unknown_plan_changes_nothing(env, capsys)           # ["gemini", "50"]
def test_a_window_without_a_reset_time_has_no_starts_again(env, capsys)   # table row and "until the share is raised."
def test_codex_means_gpt(env, capsys)
def test_limit_shows_what_the_app_shows(env, client)            # every count equals GET /usage's ftccad_used (done means)
```
- [ ] **Step 2: Run `pytest server/tests/test_admin.py -v`.** Expected: new tests FAIL.
- [ ] **Step 3: Implement.** It needs no more rights than `add-laptop`: the `ftccad-server` wrapper already runs it as `ftccad`. Add `limit` to the wrapper's comment and a README line: "How much FTC CAD may use of each plan limit: `sudo ftccad-server limit` (shows it), `sudo ftccad-server limit 50` (both plans), `sudo ftccad-server limit claude 60` (one plan). The next job follows it; no restart."
- [ ] **Step 4: Run `pytest server/tests -v`.** Expected: PASS.
- [ ] **Step 5: Commit** `feat(server): ftccad-server limit shows and changes FTC CAD's share`.

### Task 9: The app shows what is left for FTC CAD

**Files:** Modify `app/src/lib/usage.ts`, `app/src/lib/protocol.ts`, `app/src/components/{ModelPicker.tsx,UsageLine.tsx}`, `app/src/App.css`. Test: `app/src/lib/usage.test.ts` (plain), `app/src/lib/protocol.test.ts` (plain), `app/src/components/ModelPicker.test.tsx` (chrome).

**Interfaces — Consumes:** Task 7's `/usage` fields and messages. **Produces:**
```ts
interface Limit { ...; ftccad_used?: number }           // missing: 0
interface Plan { ...; share?: number }                  // missing: 100 (an older server)
type JobState = ... | "checking"
interface Refusal { kind: "share_used" | "share_unknown"; cli: string; share: number; window?: Limit["window"] | null; model?: string | null; used?: number | null; resets_at?: string | null }
// ErrorMessage.refusal?: Refusal; JobStateMessage.refusal?: Refusal
function leftForFtcCad(limit: Limit, share: number): number   // share 100: 100 - used_percent; else max(0, min(share - ftccad_used, 100 - used_percent))
function ftcCadUsageFor(usage: Usage | null, model: Model, now: number): UsageText   // the usage line
function ftcCadRows(usage: Usage, models: Model[], now: number): { title: string; rows: ShareRow[]; plans: string; checked: string }
function ftcCadSummary(usage: Usage | null, models: Model[], now: number): Summary | null
interface ShareRow { label: string; left: number | null; amount: string | null; detail: string | null; isUsedUp: boolean; isLow: boolean; isOld: boolean; text?: string }
```
Exact copy (spec 3.5):
- Summary, always at the top of the list (sticky while it scrolls): "Left for FTC CAD: Claude 19% · Fable 10% · GPT 50%" (tightest window of each kind of model, both share and plan counted).
- Plans block: title "FTC CAD may use 50% of each limit" (settled for different shares: "FTC CAD may use 60% of each Claude limit, 50% of each GPT limit"); a row "Claude, this week" with its bar and "19% left", then a second line "FTC CAD used 31 of its 50 · until Mon 9:00". The end of a week or month is named on the first row that has that end, not again on the rows below it. The second line is left out when FTC CAD used 0 and the plan is not the tighter one. When the plan has less left than FTC CAD's share: "Your plan has 6% left this week". At the share, one line in the warning colour and in words: "Claude, this week: 0% left. FTC CAD used 50 of its 50 · starts again Mon 9:00". Over it: "FTC CAD used 52 of its 50", still 0% left. A plan at share 0: "FTC CAD may not use Claude (share set to 0)."
- Under the rows: "Your plans: Claude 62% left · GPT 88% left", then "Checked 4 min ago. Change the share on the Jetson." where "Change the share on the Jetson." has the tooltip "Only on the Jetson: sudo ftccad-server limit 50 (both plans), or sudo ftccad-server limit claude 60 (one plan)". The line "Anything else you do on these plans counts too." goes.
- Usage line under the panel: "FTC CAD: 19% left · Claude, this week", with " · 2 h ago" only when over an hour old (today's "old" state).

- [ ] **Step 1: Write failing tests:**
```ts
test("what is left for FTC CAD is the smaller of its share and the plan")      // 31 of 50, plan 62 left -> 19; plan 6 left -> 6
test("share 100 is the plan's own limit only")
test("a count over the share is 0% left and says the real count")              // "FTC CAD used 52 of its 50"
test("the short line says what is left for FTC CAD for each kind of model")   // exact summary text above
test("each window has two lines, and the end of a week is named once")
test("at the share the row says it in words")                                 // exact text, isUsedUp
test("a plan with less left than the share says so")
test("a plan at share 0 says FTC CAD may not use it")
test("the usage line says what is left for FTC CAD and names the window")
test("an older server without shares shows the plans' own limits")
test("every fixture parses, also the refusal and checking ones")              // protocol.test.ts
// ModelPicker.test.tsx (chrome)
test("the list says what is left for FTC CAD at its top and keeps it there while it scrolls")
test("the tooltip of 'Change the share on the Jetson.' has the command")
test("at 256 pixels nothing in a share row is cut")
```
- [ ] **Step 2: Run `npm test -- --project plain` and `npm test -- --project chrome` in `app/`.** Expected: new tests FAIL.
- [ ] **Step 3: Implement.** The used-up row's colour is the existing warning colour in light and dark; the words carry the meaning too.
- [ ] **Step 4: Run both projects.** Expected: PASS.
- [ ] **Step 5: Commit** `feat(app): the model list and the usage line say what is left for FTC CAD`.

### Task 10: The app before sending and when a job is refused

**Files:** Modify `app/src/state/{workspace.ts,session.ts}`, `app/src/components/{AssistantPanel.tsx,Strip.tsx}`, `app/src/lib/failure.ts`, `app/src/lib/usage.ts`. Test: `app/src/state/workspace.test.ts`, `app/src/state/session.test.ts` (plain), `app/src/lib/failure.test.ts` (plain), `app/src/components/AssistantPanel.test.tsx` (chrome).

**Interfaces — Consumes:** Task 9. **Produces:**
```ts
function shareUsedUp(usage: Usage | null, model: Model, models: Model[], now: number): string | null   // the hint, or null
function refusalText(refusal: Refusal, models: Model[], now: number): string   // without "Not started:"
// session: SessionState.canRetry?: boolean; Job.refusal?: Refusal
```
Exact copy (spec 3.5):
- Hint under the box, shown as soon as the box has the focus, before anything is typed, with Send greyed out: "FTC CAD has used its 50% of Claude this week. Starts again Mon 9:00. Pick a GPT model, or change the share on the Jetson." ("Pick a GPT model, or " only if GPT has share left; a share-0 plan: "FTC CAD may not use Claude (share set to 0). Pick a GPT model, or change the share on the Jetson."). Both used: "Both plans' shares are used. Claude starts again Mon 9:00, GPT Tue 8:00." A window without a reset time leaves out "Starts again ...".
- Refused by the server, in the strip like a used-up plan today: "Not started: FTC CAD has used its 50% of Claude this week. Starts again Mon 9:00. Your message is still in the box."
- While checking (job state `checking`): "Checking FTC CAD's share of Claude..."
- Can't check: "Not started: FTC CAD can't check its share of Claude right now. Try again in a few minutes." with a [Try again] button that sends the message in the box again.

A refusal that comes as `error` (at once) keeps the message in the box, as today's refusals do. One that comes as a failed `job.state` (its turn came) puts the job's message back into the box if the box is empty; "Your message is still in the box." is said only when the box holds that message. `failure.ts` lists "FTC CAD " among the server's own sentences, so a share refusal is never read as a used-up plan.

- [ ] **Step 1: Write failing tests:**
```ts
test("a refusal at once keeps the message in the box and says why in the laptop's time")    // workspace.test.ts
test("a job refused when its turn comes puts its message back into an empty box")          // session.test.ts
test("a new message typed meanwhile is not overwritten, and the box sentence is left out")
test("Try again after 'can't check' sends the message again")
test("a share refusal is never taken for a used up plan")                                // failure.test.ts
test("the refusal names the model's own window: of Fable this week")
test("a window without a reset time says no 'Starts again'")                    // hint and strip
// AssistantPanel.test.tsx (chrome)
test("the share hint shows when the box gets the focus, before typing, and Send is greyed out")
test("with both plans used the hint names both times")
test("the strip says it is checking the share while the job waits for a reading")
test("the app never picks another model at the share")
```
- [ ] **Step 2: Run both Vitest projects.** Expected: new tests FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run both projects.** Expected: PASS.
- [ ] **Step 5: Commit** `feat(app): say before sending and when refused that FTC CAD's share is used`.

### Task 11: Helper events go to the app, not into the chat

**Files:** Modify `server/src/ftccad_server/{adapters.py,jobs.py,hub.py,tools.py,protocol.py,design_guide.md}`. Create `protocol/fixtures/job.helper.json`. Test: `server/tests/{test_adapters.py,test_jobs.py,test_hub.py,test_tools.py,test_protocol.py}`.

**Interfaces — Consumes:** Task 1 fixtures. **Produces:**
```python
# adapters.py, new events
@dataclass
class HelperStarted: id: str; task: str
@dataclass
class HelperText: id: str; text: str
@dataclass
class HelperTool: id: str; tool: str              # our tool's short name, e.g. "run_design"
@dataclass
class HelperEnded: id: str                        # also for any top-level tool result; Jobs ignores unknown ids
# protocol.py
class JobHelper(_Model): type: Literal["job.helper"] = "job.helper"; job_id: Uuid4; number: int = Field(ge=1)
                         task: Text; state: Literal["working", "done"]; tools: list[Text]; text: Text
```
Claude: every line with a `parent_tool_use_id` is a helper's; its text never becomes `Text`. Codex: from what Task 1 recorded. `Jobs` numbers helpers 1, 2, ... per job, cuts `task` to 200 characters and `text` to its last 4,000, and sends the whole `JobHelper` when a helper starts, after each of its tool calls, and when it ends. The hub keeps the newest `JobHelper` of each number for a reconnect, as it keeps `JobText`; after a server restart they are gone (decided here: the chat then shows no helper line for that job). `ToolServer` sends one job's laptop calls one at a time, in the order they came (one `asyncio.Lock` per job); other jobs are not held up. The design guide says it can use helpers, that they have only the CAD tools, to start at most 3 at once, and to let only one helper change the design at a time, using the others for reading, measuring and pictures; and its first lines name the helper tool beside the four tools.

- [ ] **Step 1: Write failing tests:**
```python
def test_claude_helper_lines_become_helper_events_and_no_text()   # claude-helpers.jsonl: no Text holds the helper's words
def test_claude_main_text_is_unchanged_with_helpers()             # joined Text == the recorded answer
def test_codex_helper_events_from_the_recorded_run()              # or none, if Task 1 found none
async def test_no_helper_text_reaches_the_chat()                  # test_jobs: JobText never holds it; JobHelper does
async def test_helpers_are_numbered_and_end_as_done()
async def test_a_reconnect_gets_the_newest_helper_messages()      # test_hub
async def test_tool_calls_of_one_job_reach_the_laptop_one_at_a_time_in_order()   # test_tools: two calls at once, the second sent after the first's result
async def test_two_jobs_still_call_the_laptop_side_by_side()
def test_the_guide_allows_at_most_max_helpers()                   # f"at most {MAX_HELPERS} helpers" in design_guide.md
```
- [ ] **Step 2: Run `pytest server/tests -v`.** Expected: new tests FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run `pytest server/tests -v`.** Expected: PASS.
- [ ] **Step 5: Commit** `feat(server): helpers' text and tool lines go to the app in their own message`.

### Task 12: Switch helpers on where the first tests passed

Needs Task 3's recorded decision. If it says off for both, do only steps 3 to 5 (the README line) and stop.

**Files:** Modify `server/src/ftccad_server/adapters.py`, `ftc-cad-design.md` (sections 7, 8), `docs/superpowers/specs/2026-12-17-design-process-design.md`, `deploy/jetson/README.md`. Test: `server/tests/test_adapters.py`, `server/tests/test_doctor.py`.

- [ ] **Step 1: Write failing tests** for the decided state, e.g. Claude on, Codex off: `test_claude_jobs_have_helpers` (`job` builds the helper command line), `test_codex_jobs_have_none` (unchanged command line, `multi_agent` still disabled), and the existing `test_multi_agent_is_allowed_exactly_when_codex_helpers_are_on`. If Codex is on, `multi_agent` moves from `CODEX_DISABLED_FEATURES` to `CODEX_ALLOWED_FEATURES`, and `test_the_features_are_listed_with_our_disable_flags` checks that the `features` request now lists them without `--disable multi_agent`.
- [ ] **Step 2: Run `pytest server/tests -v`.** Expected: FAIL.
- [ ] **Step 3: Set `HELPERS_ON`** (and the Codex lists if on). Update the design docs (spec section 8): the design process's "The server walks through the steps; no AI manages other AIs." becomes "The server walks through the steps; inside one step the AI may start helpers. A helper is never a step and never the Second look."; its run count gains "Helpers are not counted as runs."; `ftc-cad-design.md` section 5 step 2 "The CLI gets only our CAD tools." gains ", and the helper tool where helpers are on", section 7's "CAD tools the AI gets" gains "Tool calls of one job go to the laptop one at a time.", and section 8's "No silent swaps" gains "This also holds at FTC CAD's share, and for helpers' models." README "How a job runs" says which program has helpers and why.
- [ ] **Step 4: Run `pytest server/tests -v`.** Expected: PASS.
- [ ] **Step 5: Commit** `feat(server): helpers on for PROGRAMS, after the first tests on the Jetson`.

### Task 13: The app shows helpers as one folded line

**Files:** Modify `app/src/lib/protocol.ts`, `app/src/state/session.ts`, `app/src/components/{Chat.tsx,Strip.tsx}`. Test: `app/src/lib/protocol.test.ts`, `app/src/state/session.test.ts` (plain), `app/src/components/AssistantPanel.test.tsx` (chrome).

**Interfaces — Consumes:** Task 11 `job.helper`. **Produces:** `Job.helpers: { number: number; task: string; state: "working" | "done"; tools: string[] }[]` (a newer message for the same number replaces the older one).

Exact copy (spec 4.4): above the run's text, a disclosure like today's "worked" lines that a screen reader reads as open or closed: "Used 2 helpers" ("Used 1 helper"); open, it lists each helper's task and its tool lines. While helpers work the strip says "Working · 2 helpers" ("Working · 1 helper"). The run count is not changed by helpers.

- [ ] **Step 1: Write failing tests:**
```ts
test("job.helper parses, and a newer one replaces the older of the same number")
test("helpers show as one folded line above the answer, and open with the keyboard")
test("no helper text is in the chat outside the folded line")
test("the strip says how many helpers are working")
```
- [ ] **Step 2: Run both Vitest projects.** Expected: new tests FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run both projects.** Expected: PASS.
- [ ] **Step 5: Commit** `feat(app): helpers show as one folded line in the chat`.

### Task 14: Done on the Jetson (Vlad)

Spec section 9, the share and helpers. Vlad types every sudo line; the builder watches, then records. Use the app in dev mode on the Mac (`FTCCAD_DEV_UNSAFE=1 npm run tauri dev`) with the key from the last command of step 1.

- [ ] **Step 1: Install and check.** Bring the code over, then:
```
cd ~/ftc-cad/deploy/jetson && ./install.sh --plan && sudo ./install.sh
sudo systemctl stop ftccad-server
ftccad-server doctor --live
sudo systemctl start ftccad-server
ftccad-server add-laptop "Mac dev"
```
Pass: "All checks passed."; `ok` on `PROGRAM helpers` for each program with helpers on, a warning for one with them off.
- [ ] **Step 2: The share.**
```
sudo ftccad-server limit claude 1
```
Send one small Claude job, then a second. Pass: the second is refused with "Not started: FTC CAD has used its 1% of Claude this week. Starts again ..." and the reset time in the Mac's time, and the message is still in the box. Then `sudo ftccad-server limit claude 60` and send again. Pass: it starts, with no restart. `sudo ftccad-server limit` shows the same numbers as the model list; again after `sudo systemctl stop ftccad-server`, now with "The server is not running: these counts are from HH:MM." Then `sudo systemctl start ftccad-server` and `sudo ftccad-server limit 50`.
- [ ] **Step 3: Stop with helpers.** Send a Best job on Claude asking for 3 helpers to measure the plate. While "Working · N helpers" shows, press Stop, and within 5 seconds:
```
pgrep -u ftccad-claude -a
```
Pass: it prints nothing (and `pgrep -u ftccad-codex -a` the same for a Codex job, if Codex helpers are on). The chat shows no helper text outside "Used N helpers".
- [ ] **Step 4: Record in `deploy/jetson/README.md`**, "Measured on the Jetson": the date, the doctor result, each pass or fail above with its time, and fill in the memory line from Task 3. **Commit** `docs(deploy): the share and helpers on the Jetson`.

---

## Not in this plan

The version tree and Start from blank (spec section 5), attachments and `open_attachment`/`use_attachment` (section 6), reference photos moving to stage 2, and stopping a running job between server-run steps at the share with "Keep what's there now" (spec 3.3; today a job is one run, so it runs to its end). The Second look's helpers with only read-only tools come with the server-run steps of stage 2.
