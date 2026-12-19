# People, Invites and Positions: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every laptop belongs to a person with a position and an AI switch; a laptop joins with a one-time code and makes its own key; mentors run the team in the app, and Vlad runs it on the Jetson; the server checks every right on every request.

**Architecture:** Database layout 3 adds people, each laptop's person, codes (stored as SHA-256 only), wrong tries and the team's change list; the upgrade makes every laptop of today Vlad's. A pure `people.py` holds positions, rights, the code alphabet and the words; `store.py` enforces every rule inside one write transaction; `app.py` adds one route without a key (`POST /join`), the Team and Me routes, and a `me` message on the WebSocket; `jobs.py` refuses AI jobs by person. On the laptop, Rust makes the key and keeps it in the Credential Manager and hands the web side only its hash for joining; React gets the name prompt, the join dialog, the Team screen and greyed controls that say why.

**Tech Stack:** Python 3.12, FastAPI, SQLite, pytest (`server/tests`); Rust (Tauri 2, `keyring`, `sha2`, `getrandom`), `cargo test` in `app/src-tauri`; React 19, TypeScript, Vitest 4 with its `plain` and `chrome` projects (`app/vite.config.ts`); bash (`deploy/jetson`).

**Spec:** [2026-12-19-people-roles-and-approval-design.md](../specs/2026-12-19-people-roles-and-approval-design.md), approved 2026-12-19 with every [Call] of its section 13 as written. This plan covers step 1 of its section 9: sections 4, 5, 6.1 to 6.4, 8, and the lines of sections 10 and 11 for these parts. Not approval requests, "Changes asked", Robot requests or the robot list (section 7), and not the rights that come with Share (step 2).

## Global Constraints

- **Keys are per laptop.** The laptop makes its key (32 random bytes as 64 lowercase hex characters, in Rust) and sends only `sha256(key)` as 64 lowercase hex characters, exactly what `store._hash` computes. A key is never typed, shown, logged, or sent anywhere but the `Authorization` header (and, once, as `old_key` in a join body).
- **Codes:** 12 characters of Crockford's alphabet `0123456789ABCDEFGHJKMNPQRSTVWXYZ`, shown as `XXXX-XXXX-XXXX`. Typing is forgiving: small letters, spaces and missing dashes are fine, O is 0, I and L are 1. Stored only as `sha256(normalized code)`. One-time, valid 24 hours, dead when cancelled, when its person is removed, or when the laptop that made it is removed. At most 10 waiting invites for new people; at most 1 waiting laptop code per person (a new one cancels the older).
- **Wrong codes:** 5 wrong codes from one client address within 10 minutes, and that address waits until 10 minutes after its first wrong try. Only wrong codes count, in check or join. Counts are in the database.
- `POST /join` is the only route that answers without a key, with a body of at most 1,024 bytes, only from a Tailscale or loopback client address (`config._ALLOWED`). The code goes in the body only: never in a URL, a log line or an error report.
- **Nothing a client sends grants a position or the AI.** Positions come only from a mentor's invite or change in the app, or from the Jetson's owner commands. Unknown body fields are dropped (`extra="ignore"`).
- **The AI switch is checked by the server** when a job is asked for and again when its turn comes. Only the Jetson switches it on; the app can only switch it off, never the owner's.
- **Existing laptops keep working through the upgrade:** their keys, versions and jobs stay, and they become the laptops of one person, "Vlad", the owner, a mentor, with the AI on.
- Database layout goes from 2 to 3. Upgrade rules as in `store.py`: one `UPGRADES[2]` step and its `PRAGMA user_version` in one transaction, a checked copy `ftccad-before-layout-3-*.db` first. If another plan's layout step lands first, take the next free number and say so in the commit.
- Owner commands follow `add-laptop`'s pattern: `ftccad-server` re-runs itself as `ftccad` through the wrapper, opens the database directly, and works with the server stopped.
- Positions, in order: `none` < `builder` < `lead` < `mentor`. Screen words: "No position yet", "Builder", "Mechanical lead", "Mentor" (never "mech. lead"). Command-line words: `none`, `builder`, `mechanical lead`, `mentor`; typed as `none`, `builder`, `lead`, `mechanical-lead`, `mechanical lead`, `mentor`.
- Up to 5 laptops per person, checked when a code is used. Names: at most 40 characters after `clean_text` and `strip`; unique among people not removed, by `casefold()`.
- Times on screen follow Windows' setting (12 or 24 hours, `Intl` with the default locale); days written out ("Saturday"). The Jetson's commands write 24-hour times in the Jetson's zone. The server sends times as UTC ISO 8601; the app writes them in its own zone.
- The app fits 1366 x 768 at 150 % (911 x 480 of page), in light and dark, by keyboard alone, with a screen reader. Dialogs are 440 px wide; the Team screen opens over the 3D view (631 x 406 at 911 x 480). Colour is never the only sign. Anything greyed out stays focusable, has `aria-disabled="true"` and its reason as `aria-describedby`.
- User-facing text is copied from this plan exactly; where the spec gives a text, this plan copies it. Plain words; Vlad is they/them. No "commit", "merge", "pull request" or "push" on screen.
- No route deletes anything: removing sets `removed_at`, cancelling sets `cancelled_at`; `team_changes` has triggers that refuse UPDATE and DELETE.
- Commit only your task's files, by path (`git commit -- <paths>`); never `git add -A`, stash, reset or rebase. Every commit message ends with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

1. **A join whose answer was lost, tried again after the app was closed in between:** the pending key survives in the Credential Manager, the same code gets the same key, the server answers the same and stores one laptop. (Task 8: `the_same_code_again_gets_the_same_key_after_a_restart`; Task 3: `test_a_join_sent_again_gets_the_same_answer_and_one_laptop`)
2. **Two mentors demote or remove each other at the same moment:** the at-least-one-mentor check runs inside the same `BEGIN IMMEDIATE` transaction as the change, so one of the two is refused and a mentor stays. (Task 3: `test_two_mentors_demoting_each_other_at_once_leave_one_mentor`)
3. **Names that differ only by capitals, spaces or Unicode case** ("sam", " Sam ", "ZOË" and "zoë"): they clash as the same name, and the sentence names the typed name. (Task 3: `test_names_clash_ignoring_capitals_spaces_and_unicode_case`)
4. **The Jetson and the laptop are in different time zones:** "ran out on" and "Try again at" are written by the app from the server's UTC time, in the laptop's zone and hour setting. (Task 9: `the ran-out and wait times are the laptop's own`)
5. **A mentor whose position is lowered while their Team screen is open:** on the next `me` message the screen shows the plain list, every mentor button is gone, and a press made in between is refused by the server with its sentence. (Task 12: `a mentor who stops being one sees the plain list at once`)

## Needed from Vlad

- Task 14 at the Jetson: typing the sudo lines, with the server stopped for the update.
- Task 14: a second Windows laptop (or a second Windows user account) to join with a code, and the updated app on Vlad's own laptop.
- After Task 14: whether to rename "Vlad" (`sudo ftccad-server rename "Vlad" "..."`).

---

### Task 1: Database layout 3, and today's laptops become Vlad's

**Files:** Modify `server/src/ftccad_server/store.py` (`LAYOUT = 3`, `LAYOUT_3`, `UPGRADES[2]`, `Store.upgrade_note`). Create `server/tests/make_layout_2_db.py`, `server/tests/fixtures/db/layout-2.db`, `server/tests/fixtures/db/layout-2.keys.json`. Test: `server/tests/test_store_layout.py`.

**Interfaces — Produces:**
```sql
-- LAYOUT_3, run by _layout_2_to_3 one statement at a time (no executescript)
CREATE TABLE people (id TEXT PRIMARY KEY, name TEXT NOT NULL, name_key TEXT NOT NULL,
    position TEXT NOT NULL CHECK (position IN ('none','builder','lead','mentor')),
    ai INTEGER NOT NULL DEFAULT 0 CHECK (ai IN (0,1)), is_owner INTEGER NOT NULL DEFAULT 0 CHECK (is_owner IN (0,1)),
    created_at TEXT NOT NULL, removed_at TEXT);
CREATE UNIQUE INDEX people_active_name ON people(name_key) WHERE removed_at IS NULL;
CREATE UNIQUE INDEX people_one_owner ON people(is_owner) WHERE is_owner = 1 AND removed_at IS NULL;
ALTER TABLE laptops ADD COLUMN person_id TEXT REFERENCES people(id);   -- only if PRAGMA table_info lacks it
ALTER TABLE laptops ADD COLUMN seen_at TEXT;
CREATE TABLE codes (hash TEXT PRIMARY KEY, person_id TEXT NOT NULL REFERENCES people(id),
    for_new_person INTEGER NOT NULL CHECK (for_new_person IN (0,1)), made_by_laptop TEXT REFERENCES laptops(id),
    created_at TEXT NOT NULL, expires_at TEXT NOT NULL, cancelled_at TEXT, used_at TEXT, used_key_hash TEXT,
    laptop_id TEXT REFERENCES laptops(id));
CREATE TABLE wrong_codes (address TEXT NOT NULL, at TEXT NOT NULL);
CREATE INDEX wrong_codes_by_address ON wrong_codes(address, at);
CREATE TABLE team_changes (n INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, by_person TEXT REFERENCES people(id),
    on_jetson INTEGER NOT NULL CHECK (on_jetson IN (0,1)),
    kind TEXT NOT NULL CHECK (kind IN ('update','invite','code','join','position','rename','ai','remove_person',
                                       'remove_laptop','cancel','owner')),
    person_id TEXT REFERENCES people(id), detail TEXT NOT NULL DEFAULT '{}');
CREATE TRIGGER team_changes_no_update BEFORE UPDATE ON team_changes BEGIN SELECT RAISE(ABORT, 'a team change is never changed'); END;
CREATE TRIGGER team_changes_no_delete BEFORE DELETE ON team_changes BEGIN SELECT RAISE(ABORT, 'a team change is never deleted'); END;
```
`_layout_2_to_3(db)`: the tables above (all `IF NOT EXISTS`, as layouts 1 and 2); then, if `laptops` has any row, one person `name="Vlad"`, `name_key="vlad"`, `position='mentor'`, `ai=1`, `is_owner=1`, every laptop row (removed ones too, for History) gets that `person_id`, and one `team_changes` row `kind='update'`, `on_jetson=1`, `person_id` = Vlad. A file with no laptops gets nobody. `Store.upgrade_note: str | None` is set when this `Store()` upgraded a file from below 3 that had laptops: `Every laptop from before is now Vlad's (the owner, a mentor, AI on). To change the name: sudo ftccad-server rename "Vlad" "..."`

- [ ] **Step 1: Make the real layout-2 file, before changing `store.py`.** `server/tests/make_layout_2_db.py OUT_DIR` exits with "Run this with the layout-2 store (commit 00dcd28)." unless `store.LAYOUT == 2`; otherwise it uses today's `Store` API only: `add_laptop("Vlad's laptop")`, `add_laptop("Vlad's desktop")`, `add_laptop("old")` then `remove_laptop("old")`, two projects with 3 versions kept by those laptops, a finished job with text and proposal, a dismissed one, a draft, a session, `set_share("claude", 40)`, `save_book("claude", {...})`. It writes `layout-2.db` and `layout-2.keys.json` (`{"Vlad's laptop": KEY, ...}`; test keys only). Run it with `cd server && .venv/bin/python tests/make_layout_2_db.py tests/fixtures/db`.
- [ ] **Step 2: Write failing tests** (each copies the fixture to `tmp_path` first):
```python
def test_a_new_database_has_the_current_layout(db_path)   # LAYOUT == 3; people, codes, wrong_codes, team_changes exist
def test_a_layout_2_database_from_todays_server_is_upgraded_to_3_and_keeps_its_data(tmp_path)
    # every layout-2 table's rows equal before, comparing layout-2 columns only; shares and share_books unchanged
def test_every_laptop_from_before_is_vlads_and_vlad_is_the_owner_mentor_with_the_ai_on(tmp_path)
    # one person: ("Vlad", "mentor", 1, 1); every laptops.person_id is theirs, "old" too; one team change "update"
def test_a_key_from_before_the_update_still_works(tmp_path)   # Store(copy).laptop_for_key(keys["Vlad's laptop"]) is not None
def test_the_upgrade_says_how_to_change_the_name(tmp_path)    # Store(copy).upgrade_note == the exact note; a second Store(copy).upgrade_note is None
def test_a_layout_2_database_without_laptops_gets_nobody(db_path)
def test_a_copy_is_kept_before_the_upgrade_to_layout_3(tmp_path)   # ftccad-before-layout-3-*.db, user_version 2, mode 0600
def test_the_step_from_layout_2_runs_inside_the_transaction(tmp_path, monkeypatch)   # then_fail as for layout 1
def test_team_changes_are_never_changed_or_deleted(store, db_path)   # raw UPDATE and DELETE raise IntegrityError
```
Update `test_a_layout_1_database_is_upgraded_to_2_and_keeps_its_data` to expect `LAYOUT` and to compare the layout-1 columns of `laptops` only.
- [ ] **Step 3: Run `pytest server/tests/test_store_layout.py -v`.** Expected: new tests FAIL.
- [ ] **Step 4: Implement** `LAYOUT_3`, `_layout_2_to_3`, `UPGRADES[2]`, `upgrade_note`. Change `Store.add_laptop(name)` to give the laptop the owner as its person, making "Vlad" as the upgrade does when there is no owner (tests and `serve_fake.py` keep working).
- [ ] **Step 5: Run `pytest server/tests -v`.** Expected: PASS, every existing test unchanged apart from step 2's update.
- [ ] **Step 6: Commit** `feat(server): database layout 3 with people; every laptop from before is Vlad's` with `server/tests/fixtures/db/*` included.

### Task 2: Positions, rights, codes and team words

**Files:** Create `server/src/ftccad_server/people.py`, `protocol/fixtures/words/team.json`. Test: `server/tests/test_people.py`.

**Interfaces — Produces:**
```python
POSITIONS = ("none", "builder", "lead", "mentor")              # low to high
SCREEN_WORDS = {"none": "No position yet", "builder": "Builder", "lead": "Mechanical lead", "mentor": "Mentor"}
CLI_WORDS = {"none": "none", "builder": "builder", "lead": "mechanical lead", "mentor": "mentor"}
def position_from_cli(word: str) -> str     # ValueError: 'There is no position called WORD. Use mentor, lead, builder or none.'
Right = Literal["keep", "make_project", "make_robot", "use_ai", "run_team"]
LEAST: dict[Right, str] = {"keep": "builder", "make_project": "builder", "use_ai": "builder", "make_robot": "lead", "run_team": "mentor"}
def may(position: str, right: Right) -> bool
def refusal(position: str, right: Right) -> str
AI_OFF = "The AI is off for you. A mentor can tell you why."
ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
def new_code() -> str                         # secrets.choice, "XXXX-XXXX-XXXX"
def normalize_code(typed: str) -> str | None  # 12 characters of ALPHABET without dashes, or None
def code_hash(normalized: str) -> str         # sha256 hex
CODE_LIFE = timedelta(hours=24); MAX_LAPTOPS = 5; MAX_WAITING_INVITES = 10; MAX_NAME = 40
WRONG_TRIES = 5; WRONG_WINDOW = timedelta(minutes=10)
def clean_name(typed: str) -> str             # clean_text + strip; ValueError "Type a name." / "Use at most 40 characters for a name."
def name_key(name: str) -> str                # clean_name(name).casefold()
def laptop_name_for(name: str) -> str         # "Sam's laptop"
def free_laptop_name(wanted: str, taken: set[str]) -> str   # "Sam's laptop", then "Sam's laptop 2", "Sam's laptop 3"
def change_text(kind: str, by: str, person: str, detail: dict) -> str
def day_time(at: datetime, now: datetime) -> str   # "Saturday 10:42" within 7 days, else "12 Dec 10:42"; in now's zone
```
`refusal` texts (P is `SCREEN_WORDS[position]`): keep "Builders and up can keep versions on the Jetson. Your position: P."; make_project "Builders and up can make projects. Your position: P."; use_ai "Builders and up can use the AI. Your position: P."; make_robot "Mechanical leads and mentors can make a robot project. Your position: P."; run_team "Only mentors can change the team. Your position: P."

`change_text` (`by` is a name, or `"Vlad (on the Jetson)"` built by the caller; a removed person's name gets " (removed)" from the caller): update "The update made PERSON the owner, a Mentor, with the AI on, with every laptop from before"; invite "BY invited PERSON as a POSITION"; code "BY made a code for another laptop of PERSON"; join "PERSON joined on LAPTOP"; position "BY made PERSON a POSITION"; rename "BY renamed OLD to PERSON"; ai "BY switched the AI on for PERSON" / "...off for PERSON"; remove_person "BY removed PERSON from the team"; remove_laptop "BY removed the laptop LAPTOP of PERSON"; cancel "BY cancelled the code for PERSON"; owner "BY made PERSON the owner". POSITION is the screen word. `team.json` lists each case's inputs and text; Task 9 tests the app's copy of the code rules against the `codes` part of the same file.

- [ ] **Step 1: Write failing tests:**
```python
def test_a_new_code_has_three_groups_of_four_from_crockfords_alphabet()   # 1000 codes: re.fullmatch(r"[0-9A-HJKMNP-TV-Z]{4}(-[0-9A-HJKMNP-TV-Z]{4}){2}")
@pytest.mark.parametrize("typed", ["kd7f-qx3m-pw9t", "KD7F QX3M PW9T", "kd7fqx3mpw9t", " KD7F-QX3M-PW9T "])
def test_typing_a_code_is_forgiving(typed)                  # normalize_code(typed) == "KD7FQX3MPW9T"
def test_o_is_zero_and_i_and_l_are_one()                    # normalize_code("oil0-qx3m-pw9t") == "0110QX3MPW9T"
@pytest.mark.parametrize("typed", ["", "KD7F-QX3M-PW9", "KD7F-QX3M-PW9TX", "KD7F-QX3M-PW9U", "KD7F/QX3M/PW9T"])
def test_what_is_not_a_code_is_none(typed)
def test_each_position_may_do_what_the_table_of_4_2_says()   # the full matrix
def test_a_refusal_names_the_right_and_the_position()          # exact texts above
def test_positions_on_the_command_line()                      # lead, mechanical-lead, "Mechanical Lead" -> "lead"; "boss" -> ValueError text
def test_names_are_cleaned_and_compared_ignoring_case()       # name_key("  ZOË ") == name_key("zoë"); 41 chars -> ValueError
def test_laptop_names()                                       # laptop_name_for("Sam") == "Sam's laptop"; free_laptop_name with "Sam's laptop" taken -> "Sam's laptop 2"
def test_team_words_match_the_shared_fixture()                # every case of protocol/fixtures/words/team.json
def test_day_time_writes_the_day_out()                        # "Saturday 10:42"
```
- [ ] **Step 2: Run `pytest server/tests/test_people.py -v`.** Expected: FAIL, module not found.
- [ ] **Step 3: Implement `people.py`.**
- [ ] **Step 4: Run it.** Expected: PASS.
- [ ] **Step 5: Commit** `feat(server): positions, rights, codes and the team's words`.

### Task 3: The store keeps people, codes and joins, and enforces every rule

**Files:** Modify `server/src/ftccad_server/store.py`. Test: create `server/tests/test_store_people.py`.

**Interfaces — Consumes:** Tasks 1 and 2. **Produces:**
```python
@dataclass(frozen=True)
class Caller: laptop_id: str; laptop_name: str; person_id: str; name: str; position: str; ai: bool; is_owner: bool
@dataclass(frozen=True)
class NewCode: code: str; person_id: str; name: str; position: str; expires_at: str   # code shown once, "XXXX-XXXX-XXXX"
class TeamRefused(Exception):     # str(): the sentence, shown as it is
    problem: Literal["name", "position", "rights", "owner", "mentor", "full", "invites", "wrong", "used", "ran_out",
                     "cancelled", "too_many", "not_found", "key"]
    at: str | None                # UTC ISO: when a code ran out, or until when an address waits
JETSON = None                     # `by` for the Jetson's commands
# keys
def caller_for_key(self, key: str) -> Caller | None        # None also when the laptop or its person was removed
def key_was_removed(self, key: str) -> bool                # the key's laptop exists and was removed
def caller(self, laptop_id: str) -> Caller | None
def laptop_for_key(self, key: str) -> str | None           # kept: caller_for_key(key).laptop_id
def seen(self, laptop_id: str, now: datetime) -> None
# the team
def invite(self, name: str, position: str, by: Caller | None, now: datetime) -> NewCode
def new_laptop_code(self, person_id: str, by: Caller | None, now: datetime) -> NewCode
def cancel_code(self, person_id: str, by: Caller | None) -> None
def set_position(self, person_id: str, position: str, by: Caller | None) -> None
def rename(self, person_id: str, name: str, by: Caller | None) -> None
def set_ai(self, person_id: str, on: bool, by: Caller | None) -> None
def remove_person(self, person_id: str, by: Caller | None) -> None
def remove_laptop_by_id(self, laptop_id: str, by: Caller | None) -> None
def remove_laptop(self, name: str) -> bool                  # kept for the Jetson, by laptop name
def set_owner(self, person_id: str) -> None                 # the Jetson only
def person_named(self, name: str) -> dict | None            # by name_key, not removed
def team(self, now: datetime) -> list[dict]                 # every person not removed, owner first, then by created_at:
    # {id, name, position, ai, is_owner, seen_at, laptops: [{id, name, seen_at}], code: {for_new_person, expires_at, made_by_laptop} | None, ran_out: bool}
def changes(self) -> list[dict]                             # newest first: {at, text}, names live, via people.change_text
# joining
def check_code(self, typed: str, address: str, now: datetime) -> tuple[str, str]    # (name, position); uses nothing up
def join(self, typed: str, laptop_name: str, key_hash: str, old_key: str | None, address: str, now: datetime) -> Caller
```
Rules, all checked inside the one `BEGIN IMMEDIATE` transaction of the change (spec 4 and 5):
- `by` is a `Caller` (the app) or `JETSON`. The app may change the team only as a mentor (`refusal(position, "run_team")`, problem "rights"). The Jetson may do everything.
- The owner: only the Jetson renames, removes, changes the position or the AI of, removes a laptop of, or makes a code for the owner; the app gets "The owner is changed on the Jetson." (problem "owner"). The owner may make a code for themselves from their own laptop.
- A laptop code for someone whose AI is on, or for the owner, is made only by that person or the Jetson: "Only NAME or the Jetson can make a code for another laptop of NAME." (problem "rights"). Anyone may make a code for themselves.
- In the app, a change that leaves no active mentor is refused: "The team needs at least one mentor." (problem "mentor"). The Jetson may.
- `set_ai(on=True)` from the app: "Only Vlad can switch the AI on, on the Jetson." (problem "rights").
- Names: "There is already a NAME on the team. Add a last name or an initial." with the typed name (problem "name").
- Invites: a code for a person who has never had a laptop counts as an invite (`for_new_person=1`); the 11th waiting one: "There are 10 invites waiting, the most. Cancel one first." (problem "invites"). A new code for a person cancels their older waiting one. `invite` for a name on the team is refused (the Jetson command handles that case itself, Task 4). The first `invite(..., "mentor", JETSON, ...)` when there is no active owner makes that person the owner (AI stays off: "It is off for every new person").
- Removing a person sets `removed_at` on the person and all their laptops. Removing a laptop sets its `removed_at`. Codes are dead at use when cancelled, ran out, used, their person removed, or `made_by_laptop` removed.
- `check_code` and `join`: first, if `address` has `WRONG_TRIES` rows newer than `now - WRONG_WINDOW`, refuse "too_many" with `at` = the oldest of them + `WRONG_WINDOW`: "Too many wrong codes from this laptop. Try again at 10:40." (Jetson time; the app writes its own). A code that `normalize_code` refuses, or whose hash has no row, is wrong: one `wrong_codes` row is committed (in its own transaction) and "This code isn't right. Check it, or ask a mentor for a new one." (problem "wrong"). Rows that match say more and are not wrong tries: used "This code was already used."; ran out "This code ran out on Saturday 10:42. Ask for a new one." (`at` = expires_at); dead otherwise "This code was cancelled. Ask a mentor for a new one." (problem "cancelled").
- `join`: `key_hash` must match `^[0-9a-f]{64}$` (else "key": "This laptop's key can't be used. Try again."). A code already used **with the same key_hash** gives the same `Caller` again and changes nothing. The 6th active laptop: "NAME has 5 laptops, the most. Remove one first." (problem "full"). `old_key`, when it names an active laptop, removes that laptop in the same transaction. The laptop name is `free_laptop_name(clean(laptop_name) or laptop_name_for(person), taken)`. The code gets `used_at`, `used_key_hash`, `laptop_id`; a team change `join`. A `key_hash` that another laptop already has: problem "key".
- Every team change writes one `team_changes` row with `by_person` (None for the Jetson), `on_jetson`, `kind`, `person_id`, `detail` JSON (`{"position": p}`, `{"from": old}`, `{"on": bool}`, `{"laptop": name}`).

- [ ] **Step 1: Write failing tests** (`now` a fixed UTC datetime; Callers from `store.caller(laptop_id)` of laptops joined through `invite` + `join`):
```python
def test_an_invite_makes_a_person_and_a_code_that_is_stored_only_as_its_hash(store, db_path)   # the code text is in no column of any table
def test_check_says_whose_code_it_is_and_uses_nothing_up(store)
def test_join_ties_the_sent_hash_to_the_person_with_the_invites_position(store)   # caller_for_key(key).position == "builder", ai False
def test_a_code_works_once(store)                         # second join with another hash: "This code was already used."
def test_a_join_sent_again_gets_the_same_answer_and_one_laptop(store)
def test_a_code_runs_out_after_24_hours(store)            # now + 24 h: "ran_out", at == expires_at
def test_a_cancelled_code_and_one_whose_maker_was_removed_give_no_key(store)
def test_five_wrong_codes_make_an_address_wait_and_a_restart_does_not_reset_it(db_path)   # new Store on the same file still refuses
def test_a_right_code_from_another_address_works_while_one_waits(store)
def test_used_and_ran_out_codes_are_not_counted_as_wrong(store)
def test_the_sixth_laptop_is_refused_when_the_code_is_used(store)   # "Sam Lee has 5 laptops, the most. Remove one first."
def test_joining_again_with_the_old_key_removes_the_old_laptop_in_the_same_step(store)
def test_laptop_names_clash_with_a_number(store)          # "Sam's laptop 2"
def test_names_clash_ignoring_capitals_spaces_and_unicode_case(store)
def test_a_removed_persons_name_can_be_used_again(store)
def test_only_mentors_change_the_team_from_the_app(store) # builder Caller -> "Only mentors can change the team. Your position: Builder."
def test_a_mentor_cannot_make_a_code_for_the_owner_or_for_someone_whose_ai_is_on(store)
def test_a_person_can_make_and_cancel_a_code_for_their_own_next_laptop(store)   # also with No position yet and with the AI on
def test_the_owner_is_changed_only_on_the_jetson(store)  # rename/remove/position/ai/laptop of the owner from a mentor Caller -> refused
def test_the_app_can_switch_the_ai_off_and_never_on(store)
def test_the_last_mentor_cannot_remove_themselves_or_change_their_own_position_in_the_app(store)
def test_two_mentors_demoting_each_other_at_once_leave_one_mentor(db_path)   # two threads, each its own Store, a Barrier before the call
def test_the_jetson_can_leave_the_team_without_a_mentor(store)
def test_removing_a_person_switches_off_all_their_laptops_and_kills_their_codes(store)
def test_removing_one_laptop_stops_only_its_key_and_its_codes(store)
def test_at_most_10_waiting_invites_and_one_laptop_code_per_person(store)
def test_the_first_mentor_invited_on_the_jetson_is_the_owner_with_the_ai_off(db_path)
def test_every_change_is_in_the_change_list_with_live_names(store)    # after rename, older lines show the new name
def test_a_typed_name_gives_no_rights(store)              # a builder whose laptop is named "Ms. Rivera" is still a builder
```
- [ ] **Step 2: Run `pytest server/tests/test_store_people.py -v`.** Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run `pytest server/tests -v`.** Expected: PASS.
- [ ] **Step 5: Commit** `feat(server): people, codes and joining, with every rule in the store`.

### Task 4: The owner's commands on the Jetson

**Files:** Modify `server/src/ftccad_server/admin.py`, `deploy/jetson/ftccad-server` and `deploy/jetson/ftccad.env` (comments: the new commands in place of add-laptop), `deploy/jetson/install.sh` (last lines), `deploy/jetson/README.md` (install step 7, "Every day", a new "People" section, "Who can see what"), `server/tests/serve_fake.py` (docstring). Test: `server/tests/test_admin.py`, `server/tests/test_deploy.py`.

**Interfaces — Consumes:** Task 3. **Produces:** `ftccad-server invite NAME [--role POSITION]`, `people [--changes]`, `role NAME POSITION`, `ai NAME on|off`, `rename NAME NEW`, `remove-person NAME`, `remove-laptop LAPTOP` (as today), `owner NAME`, `add-laptop [NAME]`. `def people_table(store: Store, now: datetime) -> str`.

Exact output (copy it; times in the Jetson's zone, `people.day_time` in `invite`, `words.moment` in `people`; ADDRESS is `FTCCAD_PUBLIC_HOST`, which the wrapper sets, else "the Jetson's Tailscale address (tailscale ip -4)"):
```
$ ftccad-server invite "Ms. Rivera" --role mentor
Invite for Ms. Rivera, mentor. AI: off.
Code: KD7F-QX3M-PW9T
It works once, until Saturday 10:42.
In the app: Join with a code. Server address: 100.104.22.23

$ ftccad-server invite "Sam Lee"
Sam Lee is already on the team (builder).
Code for Sam Lee's next laptop: 7HN2-WQ4E-R8ZC, until Saturday 10:45.

$ ftccad-server people
Owner: Vlad

  Vlad         mentor           AI on   Vlad's laptop, Vlad's desktop
  Ms. Rivera   mentor           AI off  Rivera laptop
  Sam Lee      builder          AI off  Sam's laptop
  Ana Cruz     mechanical lead  AI off  invite waiting, until Sat 10:42

Change it:  sudo ftccad-server role "NAME" lead
            sudo ftccad-server ai "NAME" on
            sudo ftccad-server rename "NAME" "NEW NAME"
            sudo ftccad-server remove-person "NAME"
            sudo ftccad-server remove-laptop "LAPTOP"
See who changed what:  sudo ftccad-server people --changes
```
Columns: name padded to the longest name + 3, position to 17, AI to 8. A person without a laptop: "invite waiting, until Sat 10:42", "invite ran out", or "no laptop yet". The first mentor made as owner adds the line "Ms. Rivera is the owner: the AI runs on their Claude and ChatGPT plans. Switch it on with: sudo ftccad-server ai \"Ms. Rivera\" on". `people` with nobody: "Nobody is on the team yet. Make the first mentor, who becomes the owner: sudo ftccad-server invite \"NAME\" --role mentor". `people --changes`: one line per change, newest first, `f"{moment}  {text}"`, `by` for Jetson changes is "OWNER (on the Jetson)".

Other outputs (exit 0 unless said): role "Sam Lee is now a mechanical lead."; ai off "The AI is now off for Sam Lee."; ai on asks first (not for the owner) and reads one line: `The AI runs on Vlad's Claude and ChatGPT plans. Their rules may not allow other people's requests (main design, section 3). Switch it on for Sam Lee? [y/N] `, then "The AI is now on for Sam Lee." for `y`/`yes`, else "Nothing was changed."; rename "Sam Lee is now called Sam L."; remove-person "Removed Sam Lee from the team. Their 2 laptops no longer work."; owner "Ms. Rivera is now the owner."; add-laptop (exit 1, no database opened): `Laptops now join with a code: sudo ftccad-server invite "NAME" --role builder`. Errors, exit 1, nothing changed: "Nobody called NAME is on the team."; a new person without `--role`: `NAME is not on the team yet. Give a position: sudo ftccad-server invite "NAME" --role builder`; a different role for someone on the team: `Sam Lee is already a builder. To change it: sudo ftccad-server role "Sam Lee" lead`; every `TeamRefused` sentence as it is. Any command whose `Store()` has an `upgrade_note` prints it first; `serve` logs it with `log.info`.

- [ ] **Step 1: Write failing tests** (TZ `Europe/London`, a frozen `now` through a module-level `_local_now` patch; codes read from the output):
```python
def test_invite_prints_the_code_once_and_the_address(env, capsys)     # exact 4 lines; the code is in the database only as its hash
def test_invite_for_someone_on_the_team_makes_a_code_for_their_next_laptop(env, capsys)
def test_invite_refuses_a_different_role_and_a_new_person_without_one(env, capsys)
def test_the_first_mentor_invited_on_an_empty_jetson_is_the_owner(env, capsys)
def test_people_shows_the_table_exactly(env, capsys)
def test_people_changes_lists_who_changed_what_newest_first(env, capsys)
def test_role_takes_every_spelling_of_a_position(env, capsys)
def test_ai_on_asks_first_and_no_changes_nothing(env, capsys, monkeypatch)   # stdin "n\n", "" (EOF), "y\n"
def test_ai_on_for_the_owner_asks_nothing(env, capsys)
def test_rename_remove_person_and_owner(env, capsys)
def test_the_jetson_can_change_the_owner_and_the_last_mentor(env, capsys)
def test_add_laptop_prints_the_sentence_about_codes_and_makes_no_key(env, capsys)   # exit 1, no database file created
def test_the_update_note_is_printed_once_by_the_command_that_upgraded(env, capsys)  # copy of fixtures/db/layout-2.db
def test_the_commands_work_with_the_server_stopped(env, capsys)
```
Replace `test_add_laptop_prints_the_key_once_and_it_works`, `test_adding_an_active_name_again_is_refused`, `test_laptop_names_with_spaces_match_in_the_command_line`, `test_a_laptop_name_with_broken_characters_still_gives_its_key`, `test_a_locked_database_is_not_called_a_folder_problem` and the `add-laptop` uses in `test_remove_laptop_stops_its_key_and_frees_the_name`, the backup tests and `test_a_database_from_a_newer_server_is_a_plain_message` by `invite` and `Store.add_laptop`; their assertions stay. In `test_deploy.py`, the wrapper test calls `invite "Sam Lee"` instead of `add-laptop desk`, and the install output test expects the new last line.
- [ ] **Step 2: Run `pytest server/tests/test_admin.py server/tests/test_deploy.py -v`.** Expected: new tests FAIL.
- [ ] **Step 3: Implement.** install.sh's last "Next" line becomes `say "  5. Make the first mentor (you):          ftccad-server invite \"NAME\" --role mentor    (prints a code)"`. README install step 7: "Make yourself the first mentor, who is the owner: `ftccad-server invite "Vlad" --role mentor`. Type the address and the code in the app ("Join with a code"). Then switch your AI on: `sudo ftccad-server ai "Vlad" on`." A new section "People" after "Every day" with the command list above, the shop-laptop rule ("A shared shop laptop is invited as a person of its own, named for the laptop ("Shop laptop"), as a Builder at most, because anyone at it acts as that person."), "Each new person must be on Tailscale before their invite; you add them in Tailscale yourself.", and the update note. "Who can see what": "App users need nothing but port 8787 over Tailscale and a code from a mentor."
- [ ] **Step 4: Run `pytest server/tests -v`.** Expected: PASS.
- [ ] **Step 5: Commit** `feat(server): invite, people, role, ai, rename, remove-person and owner on the Jetson; add-laptop moves to invites`.

### Task 5: `POST /join`, the only route without a key

**Files:** Modify `server/src/ftccad_server/app.py`, `server/src/ftccad_server/config.py` (`is_allowed_address(text: str) -> bool` over `_ALLOWED`), `ftc-cad-design.md` (section 7 "Pairing", section 10 stage 4). Test: create `server/tests/test_join.py`; modify `server/tests/test_api.py` (`ROUTES`, `test_every_route_refuses_missing_or_wrong_key`).

**Interfaces — Consumes:** Task 3. **Produces:**
```python
MAX_JOIN_BODY = 1024
class JoinBody(_Body):
    code: Annotated[Text, Field(max_length=40)]
    check: bool = False
    laptop_name: Annotated[Text, Field(max_length=60)] | None = None   # needed unless check
    key_hash: Annotated[str, Field(pattern="^[0-9a-f]{64}$")] | None = None
    old_key: Annotated[str, Field(max_length=200)] | None = None
# POST /join
#   check: 200 {"name", "position"}
#   join:  200 {"name", "position", "ai", "is_owner", "laptop_name"}
#   refused: 400 {"error", "problem", "at"?}; too_many: 429 {"error", "problem": "too_many", "at"}
REMOVED = "This laptop was removed from the team. Ask a mentor for a new code."   # 401 for a removed laptop's key
```
`_Gate`: a request with scope path exactly `/join` and method `POST` goes on without a key check (an `Authorization` header is ignored there) with `_limited(receive, MAX_JOIN_BODY)`, a `content-length` over 1,024 is answered 413 before reading, and a client address for which `is_allowed_address` is false is answered 403 "This address can't join." (never in normal use: the server listens only on Tailscale or loopback). Every other request goes through the key check as today, now with `caller_for_key`, putting the `Caller` in `scope["state"]["caller"]` and calling `store.seen` at most once a minute per laptop. A refused key that `key_was_removed` answers 401 with `REMOVED`, else as today. A request validation error on `/join` says "The request is not valid." and never echoes the body.

- [ ] **Step 1: Write failing tests** (with `serving` from `test_api.py`; the test makes a key with `secrets.token_hex(32)` and sends its `hashlib.sha256(key.encode()).hexdigest()`):
```python
async def test_join_is_the_only_route_that_answers_without_a_key(server)   # POST /join without a key answers 400 for a wrong code; GET /join, /join/ and POST /join?x=1 with a key-less request: 401 or 405 with no body read
async def test_a_join_body_over_1_kb_is_refused(server)                    # 413
async def test_check_says_whose_code_it_is_and_does_not_use_it_up(server)
async def test_join_ties_the_sent_hash_to_the_person_and_the_key_works(server)
async def test_a_code_works_once_and_a_second_try_says_already_used(server)
async def test_a_join_sent_again_gets_the_same_answer_and_one_laptop(server)
async def test_a_join_cannot_ask_for_a_position_or_the_ai(server)         # body adds "position": "mentor", "ai": true -> builder, ai false
async def test_five_wrong_codes_make_this_laptop_wait_also_after_a_restart(tmp_path)   # 429, problem too_many, at; again after serving(before=...)
async def test_a_wrong_code_and_a_ran_out_code_say_their_problem_and_time(server, monkeypatch)
async def test_the_code_is_in_no_log_line(server, caplog)                  # caplog at DEBUG for "" (all loggers): the code text and its normalized form appear nowhere
async def test_join_refuses_an_address_outside_tailscale(server)          # ASGI call with client ("192.168.1.5", 5000) -> 403
async def test_a_removed_laptops_key_hears_that_it_was_removed(server)    # 401 {"error": REMOVED}
```
- [ ] **Step 2: Run `pytest server/tests/test_join.py server/tests/test_api.py -v`.** Expected: new tests FAIL.
- [ ] **Step 3: Implement.** In `ftc-cad-design.md` section 7, "**Pairing:** each laptop is added once with a short code shown on the Jetson. Each gets its own key, which can be removed." becomes "**Pairing:** each laptop joins once with a code from a mentor's invite, or from `invite` on the Jetson. The laptop makes its own key and sends only its SHA-256; each key can be removed." Section 10 stage 4's "pairing screen" gets "(it came earlier, as the join dialog and the Team screen)".
- [ ] **Step 4: Run `pytest server/tests -v`.** Expected: PASS.
- [ ] **Step 5: Commit** `feat(server): join with a code, the only route without a key`.

### Task 6: Rights on every route, the Team routes, and `me`

**Files:** Modify `server/src/ftccad_server/app.py`, `server/src/ftccad_server/protocol.py`, `docs/superpowers/specs/2026-12-17-saving-and-sharing-design.md` (section 10). Create `protocol/fixtures/me.json`. Test: create `server/tests/test_team_api.py`; modify `server/tests/test_protocol.py`, `server/tests/test_api.py` (`ROUTES`).

**Interfaces — Consumes:** Tasks 3 and 5. **Produces:**
```python
# protocol.py
Position = Literal["none", "builder", "lead", "mentor"]
class MeMsg(_Model): type: Literal["me"] = "me"; person_id: Uuid4; name: Text; position: Position; ai: bool
                     is_owner: bool; laptop_name: Text                    # in ServerMessage
# routes (all need a key; 403 {"error": sentence} for a TeamRefused "rights"/"owner"/"mentor", 400 for the others, 404 "Nobody like that is on the team.")
GET  /me                               -> {person_id, name, position, ai, is_owner, laptop_id, laptop_name, laptops: [{id, name, seen_at}], code_until}
POST /me/code                          -> {code, name, position, expires_at}
POST /me/code/cancel                   -> {}
POST /me/laptops/{laptop_id}/remove    -> {}      # own laptops only, this one too
GET  /team                             -> {is_mentor, people: [...]}   # mentors: Store.team(); others: [{id, name, position, is_owner}]
GET  /team/changes                     -> [{at, text}]                 # mentors
POST /team/invites {name, position}    -> {code, name, position, expires_at}
POST /team/people/{person_id}/position {position}
POST /team/people/{person_id}/name {name}
POST /team/people/{person_id}/ai {on}
POST /team/people/{person_id}/code     -> {code, name, position, expires_at}
POST /team/people/{person_id}/cancel
POST /team/people/{person_id}/remove
POST /team/laptops/{laptop_id}/remove
```
Today's routes: `POST /projects` needs `make_project` (`make_robot` for kind robot), `POST /projects/{id}/versions` needs `keep`; refused with 403 and `people.refusal`. The WebSocket sends `MeMsg` right after `hub.connect`, and in `listen`, after every event and every `KEY_CHECK_S`, compares `store.caller(laptop_id)` with what it sent last and sends a new `MeMsg` when it differs (a `None` closes it with 1008, as a removed laptop today). No team data goes into the hub's kept messages. No JSON answer ever holds a key, a key hash, a code hash or a code other than the one just made.

- [ ] **Step 1: Write failing tests:**
```python
@pytest.mark.parametrize("position", POSITIONS)
async def test_every_right_of_today_is_checked_for_each_position_straight_on_the_server(tmp_path, position)
    # keep, make subsystem, make robot, invite, change a position: 200 or 403 with people.refusal's sentence
async def test_a_builder_whose_laptop_is_called_ms_rivera_cannot_change_the_team(server)
async def test_a_mentor_sees_laptops_ai_and_invites_and_never_a_key_or_a_code(server)   # no stored key hash or code hash in any answer's text
async def test_everyone_else_sees_only_names_and_positions(server)
async def test_a_mentor_cannot_make_a_code_for_the_owner_or_for_someone_whose_ai_is_on(server)
async def test_the_ai_can_be_switched_off_in_the_app_and_never_on(server)
async def test_the_last_mentor_cannot_remove_themselves_or_change_their_own_position(server)
async def test_me_is_sent_when_the_connection_opens(server)
async def test_a_position_change_reaches_an_open_connection_within_30_seconds(server, monkeypatch)   # KEY_CHECK_S patched to 0.2
async def test_removing_a_person_gives_their_laptops_401_and_closes_their_connection(server, monkeypatch)
async def test_my_laptops_my_code_and_removing_my_own_laptop(server)
async def test_no_route_deletes_anything(server)              # no route has DELETE or PUT
# test_protocol.py
def test_every_fixture_round_trips()                          # me.json included
```
- [ ] **Step 2: Run `pytest server/tests -v`.** Expected: new tests FAIL.
- [ ] **Step 3: Implement.** In the saving design, section 10's title becomes "10. People and keys (replaced)" and its first line "Replaced by [people, positions and approving](2026-12-19-people-roles-and-approval-design.md), section 4 and 5." with the old lines kept below it as they are.
- [ ] **Step 4: Run `pytest server/tests -v`.** Expected: PASS.
- [ ] **Step 5: Commit** `feat(server): every right checked on the server, the Team routes, and me on the connection`.

### Task 7: The AI switch per person, enforced on jobs

**Files:** Modify `server/src/ftccad_server/jobs.py`, `server/src/ftccad_server/app.py` (passes `store.caller`), `ftc-cad-design.md` (sections 2 and 3). Test: `server/tests/test_jobs.py`, `server/tests/test_api.py`.

**Interfaces — Consumes:** Tasks 2, 3. **Produces:** `Jobs(..., caller: Callable[[str], Caller | None] = lambda laptop_id: None)`; `def why_no_ai(caller: Caller | None) -> str | None` in `jobs.py`: `None` caller means no person rules (today's tests); position below builder gives `people.refusal(position, "use_ai")`; AI off gives `people.AI_OFF`; else `None`.

`Jobs.start` raises `Refused(why_no_ai(...))` before the share check. `_may_start`, when the job's turn comes, asks again; a reason ends the job `failed` with it as `reason`, never counted for the share. A running job finishes.

- [ ] **Step 1: Write failing tests:**
```python
async def test_a_person_with_the_ai_off_cannot_start_a_job(rig)          # Refused text == AI_OFF
async def test_no_position_yet_cannot_start_a_job(rig)                    # "Builders and up can use the AI. Your position: No position yet."
async def test_a_queued_job_is_refused_when_its_turn_comes_after_the_ai_was_switched_off(rig)
async def test_a_queued_job_is_refused_when_its_turn_comes_after_the_position_dropped(rig)
async def test_a_running_job_finishes_after_the_ai_was_switched_off(rig)
# test_api.py
async def test_two_peoples_jobs_count_toward_the_one_share_and_are_refused_alike(tmp_path)   # both refusals' ErrorMsg.refusal and message equal
```
- [ ] **Step 2: Run `pytest server/tests/test_jobs.py server/tests/test_api.py -v`.** Expected: new tests FAIL.
- [ ] **Step 3: Implement.** In `ftc-cad-design.md`: section 2's "accounts for teammates" becomes "accounts with passwords (teammates are people with positions, see the 2026-12-19 design)"; section 3's "So this stays single-user." becomes "So this stays single-user unless Vlad switches the AI on for someone on the Jetson (`sudo ftccad-server ai NAME on`, which warns first)."
- [ ] **Step 4: Run `pytest server/tests -v`.** Expected: PASS.
- [ ] **Step 5: Commit** `feat(server): the AI switch per person, checked when a job is asked for and when its turn comes`.

### Task 8: The laptop makes its key and joins (Rust)

**Files:** Modify `app/src-tauri/src/settings.rs`, `app/src-tauri/src/lib.rs`, `app/src-tauri/Cargo.toml` (`sha2 = "0.11"`, `getrandom = "0.3"`: both already in `Cargo.lock`), `app/src/lib/settings.ts`. Test: `cargo test` (the `tests` module of `settings.rs`).

**Interfaces — Produces:**
```rust
// Saved (the settings file) gains: name: Option<String>
// Loaded gains: name: Option<String>; loses nothing (url, key, keeps_key, key_problem stay)
#[derive(Serialize)] #[serde(rename_all = "camelCase")]
pub struct Joining { url: String, key_hash: String }           // never the key, never the code
#[tauri::command] pub fn save_name(settings, name: String) -> Result<Loaded, String>
#[tauri::command] pub fn begin_join(app, settings, address: String, code: String) -> Result<Joining, String>
#[tauri::command] pub fn finish_join(app, settings, address: String) -> Result<Loaded, String>
#[tauri::command] pub fn forget_key(settings) -> Result<Loaded, String>
// save_server stays until Task 10, which removes it with its last caller
const NO_NAME: &str = "Type your name first.";
const CANT_JOIN: &str = "This computer can't store the key safely, so it can't join. Ask Vlad.";
```
```ts
// settings.ts
export interface Settings extends Choices { url; key; keepsKey; keyProblem; name: string | null }
export const saveName = (name: string): Promise<Settings>
export const beginJoin = (address: string, code: string): Promise<{ url: string; keyHash: string }>
export const finishJoin = (address: string): Promise<Settings>
export const forgetKey = (): Promise<Settings>
```
`begin_join`: `check_address` and `allow` as `check_server`; refuses with `CANT_JOIN` when the key store does not survive a restart, unless `Settings.forgetful_join_ok` (set in `lib.rs` to `cfg!(debug_assertions)`, so dev builds on the Mac can join with a key held in memory). It keeps a pending entry in the key store's second Credential Manager entry `"joining key"` as JSON `{url, code_hash, key}` (`code_hash` = SHA-256 of the code with spaces and dashes taken out and upper-cased; the code itself is never stored). The same url and code_hash reuse its key; anything else makes a new 32-byte key from `getrandom`. `finish_join` stores the pending key as `"server key"`, writes the address to the file (file first, put back if the key can't be stored, as `save_server` did), and drops the pending entry. `forget_key` deletes `"server key"`, keeps the name and the address. `save_name`: trimmed, 1 to 40 characters, else `NO_NAME` or "Use at most 40 characters for a name."

- [ ] **Step 1: Write failing tests** (`KeyStore::in_memory()` gets a test-only `lasting()` that says it survives a restart):
```rust
#[test] fn a_join_makes_a_key_and_gives_out_only_its_sha256()      // key_hash == hex(sha256(pending key)); serde_json of Joining has no key
#[test] fn the_same_code_again_gets_the_same_key_after_a_restart()  // a new Settings on the same KeyStore and file
#[test] fn another_code_or_address_gets_a_new_key()
#[test] fn the_typed_code_is_never_stored()                          // the pending entry's text does not contain the code in any spelling
#[test] fn finishing_a_join_keeps_the_key_and_the_address_and_drops_the_pending_one()
#[test] fn a_computer_that_forgets_the_key_cannot_join()             // forgetful_join_ok false -> CANT_JOIN
#[test] fn a_join_to_an_address_outside_tailscale_is_refused()       // BAD_ADDRESS, nothing kept
#[test] fn the_name_is_saved_and_an_empty_one_is_refused()
#[test] fn forgetting_the_key_keeps_the_name_and_the_address()
#[test] fn a_key_that_cant_be_stored_at_the_end_of_a_join_leaves_the_address_as_it_was()
```
Keep every address and Tailscale test, `the_key_stays_in_memory` and `the_key_is_kept_in_the_credential_manager` (Windows) as they are.
- [ ] **Step 2: Run `cargo test` in `app/src-tauri`.** Expected: new tests FAIL.
- [ ] **Step 3: Implement**, and register the four commands in `lib.rs`. `settings.ts` only gains the four functions here.
- [ ] **Step 4: Run `cargo test` in `app/src-tauri` and `npm run check` in `app/`.** Expected: PASS.
- [ ] **Step 5: Commit** `feat(app): the laptop makes its own key for joining and keeps it in the Credential Manager`.

### Task 9: Team words, codes, the `me` message and the server's new routes (app library)

**Files:** Create `app/src/lib/team.ts`. Modify `app/src/lib/protocol.ts`, `app/src/lib/serverClient.ts`, `app/src/lib/failure.ts`. Test: create `app/src/lib/team.test.ts` (plain); modify `app/src/lib/protocol.test.ts`, `app/src/lib/serverClient.test.ts`, `app/src/lib/failure.test.ts` (plain).

**Interfaces — Consumes:** Tasks 5, 6. **Produces:**
```ts
export type Position = "none" | "builder" | "lead" | "mentor";
export const POSITION_WORDS: Record<Position, string>;   // as the server's SCREEN_WORDS
export const POSITION_HELP: Record<Position, string> = { none: "can look and try things", builder: "can share and ask for approval", lead: "also approves", mentor: "also runs the team" };
export type Right = "keep" | "make_project" | "make_robot" | "use_ai" | "run_team";
export function may(position: Position, right: Right): boolean;
export function whyNot(me: Me | null, right: Right): string | null;   // the server's refusal texts; use_ai with the AI off: AI_OFF; null me: null
export const AI_OFF = "The AI is off for you. A mentor can tell you why.";
export function normalizeCode(typed: string): string | null;          // as people.normalize_code (fixture-tested)
export function showCode(normalized: string): string;                 // "KD7F-QX3M-PW9T"
export function spokenCode(normalized: string): string;               // "K, D, 7, F, then Q, X, 3, M, then P, W, 9, T"
export function inviteMessage(name: string, host: string, code: string, until: number, now: number): string;
  // "FTC CAD invite for Ana Cruz: server 100.104.22.23, code KD7F-QX3M-PW9T, works once until Saturday 10:42."
export function laptopNameFor(name: string): string;                  // "Sam's laptop"
export function dayTime(time: number, now: number, hour12?: boolean): string;   // "Saturday 10:42" / "Saturday 10:42 AM"; over 7 days: "12 Dec 10:42"
export function clock(time: number, hour12?: boolean): string;        // "10:40"
export function seenText(seenAt: string | null, now: number): string; // "seen now" (< 2 min), "seen 10:05", "seen Monday", "seen 12 Dec", "never seen"
export function memberRow(member: Member, now: number): string;       // "Sam Lee, Builder, AI off, seen Monday"
export function joinProblem(error: JoinError, now: number): string;   // ran_out: "This code ran out on Saturday 10:42. Ask for a new one."; too_many: "Too many wrong codes from this laptop. Try again at 10:40."; else the server's text
export interface Me { personId: string; name: string; position: Position; ai: boolean; isOwner: boolean; laptopId?: string; laptopName: string; laptops?: Laptop[]; codeUntil?: string | null }
export interface Laptop { id: string; name: string; seenAt: string | null }
export interface Member { id: string; name: string; position: Position; isOwner: boolean; ai?: boolean; seenAt?: string | null; laptops?: Laptop[]; code?: { forNewPerson: boolean; expiresAt: string } | null; ranOut?: boolean }
export interface NewCode { code: string; name: string; position: Position; expiresAt: string }
// protocol.ts: MeMessage { type: "me"; person_id; name; position; ai; is_owner; laptop_name } in ServerMessage
// serverClient.ts
export class JoinError extends ServerError { problem: string | null; at: string | null }
export async function checkCode(url: string, code: string): Promise<{ name: string; position: Position }>;
export async function joinTeam(url: string, body: { code: string; laptop_name: string; key_hash: string; old_key?: string }): Promise<{ name: string; position: Position; ai: boolean; isOwner: boolean; laptopName: string }>;
// ServerClient gains: me(), team(), changes(), invite(name, position), newCode(personId), myCode(), cancelCode(personId),
// cancelMyCode(), setPosition(personId, position), rename(personId, name), aiOff(personId), removePerson(personId),
// removeLaptop(laptopId), removeMyLaptop(laptopId)
```
`checkCode`/`joinTeam` share `#request`'s safety (`is_way_safe` first, no proxy, no redirects, 20 s) through a module-level `request(url, key: string | null, ...)`, send no `Authorization` header, post to exactly `${url}/join`, and never change any `ServerClient`'s status on a 401. A 0 status or an unsafe way rejects with `JoinError(0, "This laptop can't reach the team's server. Is Tailscale on and signed in? Vlad can add you.")`. `failure.ts` lists "The AI is off for you", "Builders and up", "Mechanical leads and mentors", "Only mentors" among the server's own sentences, so none is read as a used-up plan.

- [ ] **Step 1: Write failing tests:**
```ts
// team.test.ts
test("codes are read as the server reads them")                    // every case of protocol/fixtures/words/team.json "codes"
test("the code is shown in groups and read one character at a time")
test("the invite message is one line ready to text")              // exact text above
test("days are written out, and the hour follows the setting")     // dayTime(..., false) "Saturday 10:42", (..., true) "Saturday 10:42 AM"
test("the ran-out and wait times are the laptop's own")            // server at in UTC, TZ set to America/Los_Angeles in the test
test("a row reads in full")                                        // "Sam Lee, Builder, AI off, seen Monday"; owner "Vlad (owner), Mentor, AI on, seen now"; "Ana Cruz, Mechanical lead, AI off, invite waiting"
test("each position may do what the table of 4.2 says, and a refusal says why")   // texts equal the server's
test("the AI off says so before the position")
test("laptop names")                                               // laptopNameFor("Sam") == "Sam's laptop"
// protocol.test.ts
test("every fixture parses, also me")
// serverClient.test.ts
test("joining sends no key, puts the code only in the body, and posts to /join")
test("a 401 while joining does not mark this laptop's key as bad")
test("a wrong code is a JoinError with its problem, and no answer is about the address")
test("the team routes use POST for every change and never DELETE")
// failure.test.ts
test("the server's sentences about positions and the AI are never taken for a used up plan")
```
- [ ] **Step 2: Run `npm test -- --project plain` in `app/`.** Expected: new tests FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run it.** Expected: PASS.
- [ ] **Step 5: Commit** `feat(app): team words, codes, the me message and the team routes`.

### Task 10: The workspace knows the name, joins, and follows `me`

**Files:** Modify `app/src/state/workspace.ts`, `app/src/testingServer.ts` (answers `/join`, `/me`, `/team...` and the new invokes), `app/src/lib/settings.ts` and `app/src-tauri/src/{settings.rs,lib.rs}` (remove `saveServer`/`save_server` and the tests that only it had). Test: `app/src/state/workspace.test.ts` (plain), `cargo test`.

**Interfaces — Consumes:** Tasks 8, 9. **Produces:**
```ts
// WorkspaceState gains
name: string | null;           // typed at first start; null: ask for it
me: Me | null;                 // from GET /me and every `me` message
team: { isMentor: boolean; people: Member[] } | null;
// Workspace gains
saveName(name: string): Promise<string | null>;                           // the problem, or null
checkCode(address: string, code: string): Promise<CodeCheck>;
join(address: string, code: string): Promise<JoinProblem | null>;         // begin_join, joinTeam(laptop_name, key_hash, old_key = this.#key), finish_join, then #use
refreshTeam(): Promise<void>; changes(): Promise<{ at: string; text: string }[]>;
invite(name: string, position: Position): Promise<NewCode | string>;      // or the server's sentence
newCode(personId: string): Promise<NewCode | string>; myCode(): Promise<NewCode | string>;
cancelCode(personId: string): Promise<string | null>; cancelMyCode(): Promise<string | null>;
setPosition(personId: string, position: Position): Promise<string | null>; rename(personId: string, name: string): Promise<string | null>;
aiOff(personId: string): Promise<string | null>; removePerson(personId: string): Promise<string | null>;
removeLaptop(laptopId: string): Promise<string | null>; removeThisLaptop(): Promise<string | null>;   // forget_key after the server's yes
type CodeCheck = { name: string; position: Position } | JoinProblem;
interface JoinProblem { problem: string; field?: "address" | "code" }
// removed: saveServer, NotSaved.field "key", UNKNOWN_KEY
```
`join` laptop name: the server's existing name for a laptop that had a key, else `laptopNameFor(name)`. An unreachable server gives a problem on the `address` field and never a wrong code. A lost answer (status 0) leaves the pending key; the next `join` with the same code sends the same hash. `bad_key` now tells `REMOVED_HERE = "This laptop was removed from the team. Ask a mentor for a new code."` in place of today's `BAD_KEY`. `whyNotSend` returns `whyNot(me, "use_ai")` before the share hint. A `me` message replaces `me` and, when it changes the position or the AI, also refreshes `team` if it was loaded.

- [ ] **Step 1: Write failing tests:**
```ts
test("a laptop without a name is asked for one first")              // state.name === null after start
test("a laptop with a key from before gets the Jetson's name to start from")   // me.name "Vlad"
test("joining makes the key in Rust and the key is never in the state")        // JSON.stringify(state) has no key; invoke log: begin_join then /join then finish_join
test("a cut-off join is sent again with the same hash")
test("a laptop that had a key sends it as old_key")
test("an unreachable server is a problem of the address, not a wrong code")
test("a me message changes what may be done without a restart")      // whyNotSend before and after
test("with the AI off, sending says why")                            // AI_OFF
test("a removed laptop hears that it was removed")                   // 401 -> REMOVED_HERE
test("removing this laptop forgets its key and keeps the name")
```
- [ ] **Step 2: Run `npm test -- --project plain`.** Expected: new tests FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run it, `npm run check` and `cargo test`.** Expected: PASS.
- [ ] **Step 5: Commit** `feat(app): the workspace asks the name, joins with a code and follows the person's position`.

### Task 11: First start, joining, and Settings (screens)

**Files:** Create `app/src/components/WelcomeDialog.tsx`, `app/src/components/JoinDialog.tsx`. Modify `app/src/components/SettingsDialog.tsx`, `app/src/App.tsx`, `app/src/App.css`. Test: create `app/src/components/WelcomeDialog.test.tsx`, `app/src/components/JoinDialog.test.tsx`; rewrite the key tests of `app/src/components/SettingsDialog.test.tsx` (chrome).

**Interfaces — Consumes:** Task 10.

Exact copy (spec 6.1, 6.3):
- Welcome: title "Welcome to FTC CAD", label "What's your name?", line `This laptop will be called "Sam's laptop".` (live, from the field) and "Next, you'll join your team.", button "Continue". Empty: "Type your name first." under the field, `role="alert"`. Escape does nothing (`cancel` event prevented); the dialog's `aria-describedby` is its text. After Continue: the join dialog, unless the laptop already has a key.
- Join, first step: title "Join your team", "Server address" with help "The address a mentor gave you.", "Code" with help "12 letters and numbers.", "Laptop name: Sam's laptop" and [Change] (while not joined, opens an inline field), buttons "Not now", "Check the code".
- Join, second step: "This code is for:", "Sam Lee · Builder", `You typed "Sam" at the start. The team will call you Sam Lee.` only when the names differ, "Not you? Don't join. Ask the mentor.", buttons "Back", "Join". Then the status line "You joined as Sam Lee, Builder, on Sam's laptop." and the project list opens.
- Problems under their field with `role="alert"`; address: "This laptop can't reach the team's server. Is Tailscale on and signed in? Vlad can add you."; code: `joinProblem` sentences.
- Settings, not joined: "Your name" (editable), [Join with a code]. Joined: "Joined as Sam Lee · Builder, on Sam's laptop", then [Add another laptop of mine], [My laptops], [Remove this laptop from the team]. Add another laptop shows "Code for your next laptop", the code large, "Server address 100.104.22.23", "It works once, until Saturday 10:42.", "This code won't be shown again.", [Cancel this code] and [Done]. My laptops lists each with "seen ..." and [Remove] for the others. Remove this laptop asks: "Remove this laptop from the team? Its unsent work stays on it. To use the team's server again, it needs a new code." [Cancel] [Remove this laptop]. The key field and its help with `add-laptop` are gone; "Check for updates" stays.
- The code shows in a font where 0/O and 1/I differ (`font-family: ui-monospace, "Cascadia Mono", Consolas, monospace`), with `aria-label` = `spokenCode`. Dialogs are 440 px wide; a middle that grows scrolls, buttons stay at the bottom.

- [ ] **Step 1: Write failing tests:**
```ts
test("the name is asked first, with the focus in the field, and Enter continues")
test("Continue with an empty field says 'Type your name first.' at once")
test("Escape does nothing, and the dialog's text is its description")
test("a laptop with a key from before has the Jetson's name filled in")
test("Check the code shows who it is for, and the 'You typed' line only when the names differ")
test("Join says who joined and opens the project list")
test("a problem shows under its field and is read out")
test("Not now leaves the laptop working alone")
test("the code field takes small letters, spaces and no dashes")
test("Settings once joined says who and where, with its three buttons, and has no key field")
test("Add another laptop of mine shows the code once, read one character at a time")
test("Remove this laptop asks first")
test.for(["light", "dark"])("at 911 x 480 in %s the name, join and settings dialogs show their buttons and nothing is cut")
```
- [ ] **Step 2: Run `npm test -- --project chrome`.** Expected: new tests FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run both projects.** Expected: PASS.
- [ ] **Step 5: Commit** `feat(app): the name at first start, joining with a code, and Settings without a key field`.

### Task 12: The Team screen and invites

**Files:** Create `app/src/components/TeamScreen.tsx`, `app/src/components/InviteDialog.tsx`, `app/src/components/TeamDialogs.tsx` (Change position, Laptops, Remove, What changed). Modify `app/src/App.tsx` (top bar "Team" before "Settings"), `app/src/App.css`. Test: create `app/src/components/TeamScreen.test.tsx`, `app/src/components/InviteDialog.test.tsx` (chrome).

**Interfaces — Consumes:** Tasks 9, 10.

Exact copy (spec 6.2, 6.4):
- Team (a modal `<dialog>` over the 3D view; focus stays inside; Escape closes; focus returns to the Team button). Mentor head: "Team", [What changed], [Invite someone], [x] ("Close"). Rows: name ("Vlad (owner)"), position word, "AI on"/"AI off", `seenText` or "invite waiting" / "invite ran out". The list scrolls and shows at least 5 rows; the strip stays below. Rows are one `role="listbox"` with `role="option"` rows, `aria-selected` on the picked one, each with `aria-label` = `memberRow`. Up and Down move by person; Tab goes into the strip.
- Strip: "Sam Lee · Builder"; [Change position...]; "AI: on" [Switch off], or "AI: off. Only Vlad can switch it on.", or for the owner "AI: on. The owner's AI is set on the Jetson."; "2 laptops: Sam's laptop (Monday), Sam's desktop (Sunday)"; [Laptops...] [New code for another laptop] [Rename...]; [Remove Sam from the team] (first word of the name). Owner: no Rename, Remove, Laptops or new code, and "The owner is changed on the Jetson." Invite waiting: its position, "Runs out Saturday 10:42", [Cancel invite]. Ran out: "No laptop yet. The invite ran out." [New code]. A button the server would refuse is `aria-disabled` with its reason (the last mentor: "The team needs at least one mentor."; AI on for the owner or AI on: "Only Sam Lee or the Jetson can make a code for another laptop of Sam Lee.").
- Change position: the four positions as radio choices with `POSITION_HELP`, [Cancel] [Change position]; nothing changes before the button; then the polite status "Sam Lee is now a Mechanical lead."
- Remove: "Remove Sam Lee from the team?", "Sam's 2 laptops stop working. Sam's versions, requests and approvals stay in History.", [Cancel] [Remove Sam Lee].
- What changed: the server's lines, newest first, each with `, ${dayTime(at)}`.
- Everyone else: the same list with name and position only, and the line "Mentors and mechanical leads approve what goes into the robot."
- Invite someone: "Name", "Position" radios with help (Builder picked first), "The AI starts off. Only Vlad can switch it on.", "NAME's laptop must be on Tailscale first. Vlad sets that up." (first word of the typed name, or "Their" when empty), [Cancel] [Make the code]; the middle scrolls, the buttons stay. Then "Invite for Ana Cruz", the position word, "Code" (large, `spokenCode` label), "Server address" (the host of the app's own server address), "It works once, until Saturday 10:42.", `Ana opens FTC CAD and picks "Join with a code".`, "This code won't be shown again.", [Copy invite message] [Done]. Copy writes `inviteMessage` to the clipboard and says "Copied" for 2 seconds in a polite status. Closing before Done asks nothing.

- [ ] **Step 1: Write failing tests:**
```ts
test("a mentor sees name, position, AI and when seen, and each row reads in full")
test("everyone else sees only names and positions, and who approves")
test("Up and Down move by person, Tab goes into the strip, Escape closes and the focus goes back to Team")
test("moving through the position choices changes nothing until Change position")   // no request before the press; then the status line
test("the AI is text: Switch off for others, 'Only Vlad can switch it on.', and the owner's line")
test("the owner's strip has no Rename, Remove, Laptops or new code")
test("removing asks first, with what stays")
test("an invite waiting shows when it runs out and Cancel invite; one that ran out shows New code")
test("the last mentor's own Change position is not available and says why")
test("What changed lists the changes newest first")
test("a mentor who stops being one sees the plain list at once")     // a me message lowers the position while the screen is open
test("Invite someone: Builder is picked first, and the code is shown once with the server's address")
test("Copy invite message copies the one message and says Copied for 2 seconds")
test.for(["light", "dark"])("at 911 x 480 in %s, with 15 people the list scrolls, shows 5 rows, and the strip and the invite buttons are not cut")
test.for(["light", "dark"])("the picked row is marked in words and in the selected colour in %s")
```
- [ ] **Step 2: Run `npm test -- --project chrome`.** Expected: new tests FAIL.
- [ ] **Step 3: Implement.** The selected colour is `--accent` as a 2 px left border plus `--control` background, in both themes; the words "selected" come from `aria-selected`.
- [ ] **Step 4: Run both projects.** Expected: PASS.
- [ ] **Step 5: Commit** `feat(app): the Team screen and invites for mentors`.

### Task 13: Greyed controls say why

**Files:** Modify `app/src/components/Strip.tsx` (Keep, Keep mine, Keep mine anyway), `app/src/components/ProjectMenu.tsx` (New project), `app/src/components/AssistantPanel.tsx`, `app/src/App.tsx`. Test: `app/src/components/AssistantPanel.test.tsx`, `app/src/components/ProjectMenu.test.tsx`, `app/src/App.test.tsx` (chrome).

**Interfaces — Consumes:** Task 9 `whyNot`, Task 10 `me`. A control the person may not use keeps focus, gets `aria-disabled="true"` and `aria-describedby` pointing to a line with `whyNot(me, right)`, and does nothing when pressed. The assistant panel with the AI off shows "The AI is off for you. A mentor can tell you why." above the box, with Send not available.

- [ ] **Step 1: Write failing tests:**
```ts
test("for No position yet, Keep stays focusable, is not available, and says why")
test("New project says why for No position yet")
test("with the AI off the assistant panel says so and Send is not available")
test("a position change from the server changes the buttons without a restart")
test("a removed laptop hears that it was removed and how to come back")      // App.test.tsx: REMOVED_HERE and a Join with a code button in Settings
```
- [ ] **Step 2: Run `npm test -- --project chrome`.** Expected: new tests FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run both projects, `npm run check`, and `cargo test`.** Expected: PASS.
- [ ] **Step 5: Commit** `feat(app): what a position can't do is greyed out and says why`.

### Task 14: Done on the Jetson (Vlad)

Spec section 11, the parts of this plan. Vlad types every sudo line; the builder watches, then records.

- [ ] **Step 1: The update.** Bring the code over (README "Install", step 1), then:
```
sudo systemctl stop ftccad-server
sudo ftccad-server backup
cd ~/ftc-cad/deploy/jetson && ./install.sh --plan && sudo ./install.sh
sudo ftccad-server people
sudo systemctl start ftccad-server
```
Pass: `people` prints the update note once, then "Owner: Vlad" and every laptop that had a key, as Vlad's, "mentor", "AI on"; `/var/lib/ftccad/data` has `ftccad-before-layout-3-*.db`. With the old app still installed, Vlad's laptop still connects and runs a job.
- [ ] **Step 2: The new app on Vlad's laptop.** It asks the name with "Vlad" filled in; Continue; no join dialog. Settings says "Joined as Vlad · Mentor, on ...". Team shows Vlad (owner).
- [ ] **Step 3: A person joins.** In the app: Team, Invite someone, "Test Builder", Builder. On the second laptop (on Tailscale), first start: name "Test", Join with a code, typed with small letters and no dashes. Pass: "This code is for: Test Builder · Builder", the "You typed" line, then "You joined as Test Builder, Builder, on Test's laptop." The same code again on a third Windows account: "This code was already used." Five wrong codes from that laptop: "Too many wrong codes from this laptop. Try again at HH:MM." in the laptop's time; then
```
sudo systemctl restart ftccad-server
```
and it still waits.
- [ ] **Step 4: Rights.** On the second laptop: Send says "The AI is off for you. A mentor can tell you why."; New project works (Builder). From Vlad's laptop: Change position to No position yet; within 30 seconds the second laptop's New project says "Builders and up can make projects. Your position: No position yet." Then `sudo ftccad-server ai "Test Builder" on` asks first; answer `n`; "Nothing was changed."
- [ ] **Step 5: Removing, and the logs.** Remove Test Builder in the Team screen. Pass: within 30 seconds the second laptop says "This laptop was removed from the team. Ask a mentor for a new code." Then:
```
sudo ftccad-server add-laptop "x"
sudo journalctl -u ftccad-server --since "1 hour ago" | grep -ci "CODE-TYPED-IN-STEP-3"
```
Pass: the sentence about codes; the count is 0 (put in the code of step 3 without dashes too).
- [ ] **Step 6: Record in `deploy/jetson/README.md`**, under "Measured on the Jetson": the date, each pass or fail above with its time. **Commit** `docs(deploy): people and invites on the Jetson`.

---

## Not in this plan

Approval requests, Robot requests and its top-bar count, "Changes asked", entry IDs and the robot's main line locked to approvals (spec section 7); the rights of Share, branches and Send, and "No position yet" keeping on the laptop only (step 2 of spec section 9). The person's name next to the laptop wherever versions are listed: the app lists no versions yet (History comes with stage 2), and the server already ties every kept version to a laptop and each laptop to its person, so History can show "Sam Lee · Sam's laptop" when it is built.
