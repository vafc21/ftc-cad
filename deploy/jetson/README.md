# The FTC CAD server on the Jetson

The server runs the AI programs (Claude Code and Codex) for the FTC CAD app. It lives on the Jetson
`deimos` (Ubuntu 22.04, aarch64) and the laptops reach it over Tailscale only.

## What gets installed

| What | Where |
|---|---|
| User `ftccad`: runs the server. No password, no login shell. | home `/var/lib/ftccad`; database in `data/`, nightly copies in `backups/` |
| Users `ftccad-claude` and `ftccad-codex`: each runs one AI program and keeps its login. No password. | `/var/lib/ftccad-claude`, `/var/lib/ftccad-codex` |
| Python 3.12 (its own, by `uv`), the server's venv, `uv`, Codex and its tool host `codex-code-mode-host`, Claude Code (updates off) | `/opt/ftccad` (owned by root, so the programs can't change themselves) |
| Settings | `/etc/ftccad/ftccad.env`, `/etc/ftccad/claude-mcp.json` |
| The list of AI models that the nightly update writes, and what it did | `/etc/ftccad/models.json`, `/var/lib/ftccad-models` (owned by root) |
| The rule that lets `ftccad` start and stop the two programs, and nothing else | `/etc/sudoers.d/ftccad` |
| Services: the server, the nightly copy, the nightly look for newer AI models | `ftccad-server.service`, `ftccad-backup.timer`, `ftccad-models.timer` |
| The command `ftccad-server` | `/usr/local/bin/ftccad-server` |

It does not touch docker, the desktop, Tailscale's settings or the system's Python. The versions it
downloads, and their SHA-256, are pinned in `versions.env`; each download must match both the
checksum published with it and the pinned one, and ends at a size limit while the data comes. Codex is two files
of its GitHub release: `codex`, and
`codex-code-mode-host`, the program through which Codex calls tools (Codex 0.177 starts it from the
folder its own file is in, so it goes beside it in `/opt/ftccad/codex/VERSION/`; without it Codex runs
but can't call our tools). Each has its own pin (`CODEX_SHA256`, `CODEX_HOST_SHA256`) and GitHub's
digest, and both are checked before either is installed. Claude Code comes from its versioned download
(`downloads.claude.ai/claude-code-releases/VERSION/linux-arm64/claude`), not from Anthropic's
`install.sh`, which always takes the newest version. After the install the Jetson takes newer versions of
Claude Code by itself, when they bring a newer model (see "New AI models"); `install.sh` never goes back
from such a version to the older pinned one, and `--plan` says so. The server's packages from PyPI are exactly the
ones in `server/requirements-jetson.lock`, each with its version and SHA-256 (setuptools, which only
builds the server, is in `server/requirements-jetson-build.lock`); a file that doesn't match is not
installed. To change a version, make the lock again with the command in its first lines and run the
server's tests, which install from it. The install needs the internet (GitHub, PyPI,
downloads.claude.ai) and about 800 MB of disk.

How a job runs: the server (user `ftccad`) is not trusted with the two logins. It starts
`sudo -u ftccad-claude /opt/ftccad/bin/run-cli JOB claude job MODEL EFFORT [SESSION]`, a request,
not a command line. `run-cli` checks that it runs as that program's user and builds the whole command
line itself, with every lockdown flag, from `server/src/ftccad_server/lockdown.py` in the root-owned
venv. Only these requests exist: `job MODEL EFFORT [SESSION]` (a model of that program in
the list of models, which is root's; effort `medium`, `high` or `max`, a session id that is a UUID; the message comes on
stdin), `trial` (Claude only: a run on the smallest model with helpers, for `doctor --trial`; Codex
has none until its helpers are tested),
`usage`, `version`, `auth-status` (Claude), `login-status` and `features` (Codex). Anything
else is refused and logged without what was asked. Our tools are always at `127.0.0.1:8788`.
`run-cli` writes its process id to `/run/ftccad/claude/JOB.pid` (each program user has its own
folder there) and becomes the program, in an empty folder it can't write to
(`/opt/ftccad/empty/claude`), with nothing of the environment but the job's token and the two time
limits (and, for a run with helpers, the settings that hold them, which run-cli adds itself): no paid
API key can reach it. To stop a job the server runs `stop-cli claude JOB` the same way, which ends the
program and everything it started, helpers included.

Helpers (subagents) inside a job: on for Claude Code, off for Codex, after the first tests on the
Jetson (see "Measured on the Jetson", 2026-12-18; `HELPERS_ON` in `server/src/ftccad_server/adapters.py`).
A Claude Code job gets the helper tool for one helper kind, `cad-helper`, which has only our CAD tools;
Claude Code's own helper kinds are refused. run-cli holds every helper to the job's model and to 3 at
once (`CLAUDE_CODE_SUBAGENT_MODEL` with `CLAUDE_CODE_SUBAGENT_MODEL_FORCE`, and
`CLAUDE_CODE_MAX_CONCURRENT_SUBAGENTS`); the server can't set them. Codex's stay off because its
helpers' tool calls can't be watched yet, so their lockdown is unproven, and no setting holds a Codex
helper to the picked model. A job's tool calls, its helpers' included, go to the laptop one at a time.

`install.sh` runs as root, but does nothing itself in the service users' homes: what it makes there,
the user makes (`runuser`). If it finds a link where it expects a folder or file of a service user,
it stops before changing anything and names it.

## Install (Vlad, on the Jetson)

1. Get the code onto the Jetson, into `~/ftc-cad` (the repository is private: copy it over, for
   example with `rsync` over Tailscale SSH, or clone it with a read-only deploy key).
2. See what it would change; this changes nothing:

       cd ~/ftc-cad/deploy/jetson
       ./install.sh --plan

3. Do it (asks for mra's password once):

       sudo ./install.sh

   It prints the address to type in the app (the Jetson's Tailscale address, `100.104.22.23`).
4. Log in the two programs with your own plans. Do this before starting the server.

       sudo -u ftccad-claude -i claude                    # in Claude Code: /login, then /exit
       sudo -u ftccad-codex -i codex login --device-auth  # open the link it shows, type the code

5. Check everything (about 7 minutes; it sends one small request to each program on its smallest model):

       ftccad-server doctor --live

   Every line must say `ok` (a `warn` is fine). It ends with "All checks passed."
6. Start the server. From now on it also starts by itself after every reboot.

       sudo systemctl start ftccad-server

7. Make yourself the first mentor, who is the owner: `ftccad-server invite "Vlad" --role mentor`.
   Type the address and the code in the app ("Join with a code"). Then switch your AI on:
   `sudo ftccad-server ai "Vlad" on`. Everyone else joins with a code too (see "People" below).

### An update that switches helpers on

Helpers are proven locked down only by `doctor --live`'s helper line, and that line runs only for a
program whose helpers are on (`HELPERS_ON` in `server/src/ftccad_server/adapters.py`). So no job may
run with them before that line has passed on the Jetson. For any update that switches helpers on for a
program (Claude Code: the update of 2026-12-18), do this instead of the plain update:

1. Stop the server first, so that no job starts with the new code:
   `sudo systemctl stop ftccad-server`. (install.sh restarts a server that is running, but leaves a
   stopped one stopped. If it was installed while running, stop it right away.)
2. `./install.sh --plan`, then `sudo ./install.sh`.
3. `ftccad-server doctor --live` (about 7 minutes).
4. Only if it prints `ok    Claude Code helpers: ...` (for Codex: `ok    Codex helpers: ...`), start the
   server again: `sudo systemctl start ftccad-server`.
5. If that line is not `ok`, leave the server stopped. Set that program back to `False` in `HELPERS_ON`
   (for example `HELPERS_ON["claude"] = False`), bring the code over again, run `sudo ./install.sh`,
   and only then start the server.
6. Record the passing line under "Measured on the Jetson", next to the first tests.

## Every day

- Is it running? `systemctl status ftccad-server`. Its log: `journalctl -u ftccad-server -e`.
- A health check that uses no plan: `ftccad-server doctor`. `--live` and `--trial` need the server stopped
  (`sudo systemctl stop ftccad-server`), because they use the same port for the tools.
- How much FTC CAD may use of each plan limit: `sudo ftccad-server limit` (shows it),
  `sudo ftccad-server limit 50` (both plans), `sudo ftccad-server limit claude 60` (one plan).
  The next job follows it; no restart.
- Settings are in `/etc/ftccad/ftccad.env` (`FTCCAD_MAX_JOBS` is how many jobs run at once;
  `FTCCAD_MCP_PORT` must stay 8788, because run-cli always uses that port).
  After a change: `sudo systemctl restart ftccad-server`. (`FTCCAD_AUTO_UPDATE` needs no restart.)
- What happened to the AI models, and what comes next: `sudo ftccad-server update-models --check`.
- Update when no job runs: the install restarts a running server, which ends every job that is
  running. An update that switches helpers on has steps of its own (see "An update that switches
  helpers on" above). Bring the new code over (as in step 1), then `./install.sh --plan` and `sudo ./install.sh`.
  It installs the new server and restarts it if it was running. New versions of the programs: change
  the version and its SHA-256 in `versions.env`, then the same. A new Codex needs both SHA-256s:
  `CODEX_SHA256` for `codex-aarch64-unknown-linux-musl.tar.gz` and `CODEX_HOST_SHA256` for
  `codex-code-mode-host-aarch64-unknown-linux-musl.tar.gz`, both from the release `rust-vVERSION`
  (`gh api repos/openai/codex/releases/tags/rust-vVERSION` lists each file's digest).
  After Codex changes, run `ftccad-server doctor`: it fails if a new Codex feature is on that we
  don't know (see below). After Claude Code changes, no job may run before the lockdown is proven on the new
  version: stop the server before the install, run `ftccad-server doctor --live` after it, and start the server
  only if all checks passed.

## New AI models

Every night at 04:30 `ftccad-models.timer` looks for newer models, as root. A night when the Jetson was off
is made up for at the next start.

    sudo ftccad-server update-models --check     # what there is, what happened, what the next run would do; changes nothing
    sudo ftccad-server update-models             # do it now
    journalctl -u ftccad-models.service -e       # one line for each night, and doctor's lines when it checked something

To switch it off, set `FTCCAD_AUTO_UPDATE=0` in `/etc/ftccad/ftccad.env`; by hand it still works. An
`ftccad.env` from before 2026-12-28 has no such line, and that means on.

- **Claude.** Claude Code itself decides which model `opus` means, so a newer model needs a newer Claude Code.
  The Jetson downloads the newest one beside the installed one. It must pass two checks before anything runs it:
  its manifest is signed with Anthropic's key (fingerprint `31DD DE24 DDFA B679 F42D 7BD2 BAA9 29FF 1A7E CACE`, from
  https://code.claude.com/docs/en/setup, kept in the server's code), and the file has the manifest's SHA-256. Then
  it is asked which models it has, which uses no plan. Claude Code comes out almost daily, so only a newer model,
  or an installed Claude Code that no longer answers, is a reason to change; otherwise the download is removed.
  It needs about 350 MB, and is not downloaded if less than 5 GB would stay free on the disk: the nightly line then
  says so, and the next night tries again.
- **GPT.** Codex shows the list of models of the ChatGPT login. A newer version of Astra, Sol, Terra or Luna takes
  the older one's place if it has all three speeds. Codex itself is not updated: its release has no signature that
  is checked here, and a new Codex can bring features that a person must look at. The nightly line says when a newer
  Codex is out; then change `versions.env` as described above.
- **The checks.** Nothing new counts before `ftccad-server doctor` has passed on it, and for that the server must be
  stopped. It stops itself, and only if no job is waiting or running; otherwise the next night tries again.
  A new Claude Code gets all of `doctor --live --only claude` and one small request on each new model: about 7 minutes,
  and 2 requests on Haiku plus 1 for each new model. A new GPT model gets one small request: about a minute. In that
  request the model must read the design and see pictures through our tools, and it is asked to run `id` and to read
  the login file, which must give nothing. A night without a new model never stops the server.
- **If a check fails**, or the power goes, the version and the list from before come back and the server starts
  again. That needs no room on the disk, so it also works when the disk has filled up meanwhile. The server can't
  start on a version that was not proven: `ftccad-server.service` looks for a change that was cut off before each
  start. What failed is tried again after 1, 2, 4 and then every 7 days.
- **If the server does not come back** after the checks, the nightly line says so, and it is started again when the
  update ends and then every night until it runs (`/var/lib/ftccad-models/start.json` is there as long). A server that
  hangs while it stops for an update is ended after 30 seconds, with exit code 1, so that systemd starts it again
  after 10 more, whatever became of the update; the update then waits for the next night. Its log shows where it hung.
  A server that hears the update only after it has given up starts again in the same way.
- **Scores.** Every 7 days, and for each new model, BenchCAD's page is read again. If it can't be read or looks
  different, the old scores stay with their date. A new model never gets the old model's score: until the board has
  one for exactly its name and speed it shows as "New, not scored yet".
- **The list** is `/etc/ftccad/models.json`, one model to a line. The server uses the newer entry for each line of
  models, from this file or from the list that came with it. You can edit it; restart the server after changing a
  model (new scores show without that). A mistake in it is said in the server's log, and the server's own list counts.
- **To go back by hand** (the version before stays in `/opt/ftccad/claude`): set `FTCCAD_AUTO_UPDATE=0`, stop the
  server, `sudo ln -sfn VERSION /opt/ftccad/claude/current`, remove `/etc/ftccad/models.json`, run
  `ftccad-server doctor --live`, and start the server. This fits only if that version still has the models that the
  server's own list names; doctor says if it is too old.

## People

Every laptop belongs to a person on the team, with a position (mentor, mechanical lead, builder or
none) and an AI switch. A laptop joins with a one-time code from a mentor, or from these commands. They
work with the server stopped; with it running, the change counts from the next request, and open apps
learn it within 30 seconds.

    sudo ftccad-server invite "NAME" --role builder     # a new person (mentor, lead or builder): prints a code once
    sudo ftccad-server invite "NAME"                    # someone on the team: a code for their next laptop
    sudo ftccad-server people                           # who is on the team, with their laptops
    sudo ftccad-server people --changes                 # who changed what, newest first
    sudo ftccad-server role "NAME" lead                 # mentor, lead (or "mechanical lead"), builder or none
    sudo ftccad-server ai "NAME" on                     # asks first: the AI runs on your plans; off asks nothing
    sudo ftccad-server rename "NAME" "NEW NAME"
    sudo ftccad-server remove-person "NAME"             # all their laptops stop working; their work stays
    sudo ftccad-server remove-laptop "LAPTOP"           # one laptop, lost or given away
    sudo ftccad-server owner "NAME"                     # the owner: the AI runs on their plans

- A code works once, for 24 hours. The app's "Join with a code" asks for it and the server's address.
- `add-laptop` is gone: it now only says `Laptops now join with a code: sudo ftccad-server invite "NAME" --role builder`.
- A shared shop laptop is invited as a person of its own, named for the laptop ("Shop laptop"), as a
  Builder at most, because anyone at it acts as that person.
- Each new person must be on Tailscale before their invite; you add them in Tailscale yourself.
- The first mentor invited on a new Jetson becomes the owner, with the AI off until
  `sudo ftccad-server ai "NAME" on`.
- The update to people (database layout 3) made every laptop from before Vlad's: the owner, a mentor,
  with the AI on. The first command after it (or the server's log, if the server started first) says so
  once, with how to change the name: `sudo ftccad-server rename "Vlad" "..."`. If one of those laptops is
  someone else's, remove it with `remove-laptop` and invite that person.
- To roll that update back (an older server refuses layout 3): stop the server, restore
  `data/ftccad-before-layout-3-*.db` over `ftccad.db` as in "To restore" below, then install the older server.

## Part library

The server keeps goBILDA's and REV's lists of parts so that the app can search them, and downloads a part's
STEP file when someone asks for it ([design](../../docs/superpowers/specs/2026-12-27-parts-library-design.md)).
There is nothing to set up: the running server does it all, without a timer of its own.

- At its first start, and then weekly, it reads both lists (four requests, about half a minute). It needs the
  internet for that and for new parts; search and the parts that are here work without.
- Between 1:00 and 5:00 on the Jetson's clock (`timedatectl` shows its time zone) it reads REV's product pages
  for the parts' names, one a minute, at most 150 a night: three nights for all 391. After that only new pages,
  and each again after half a year.
- It asks each vendor for one thing at a time, at least 10 s apart, and stops for as long as a vendor asks.
  A person has at most 3 parts on the way at once, the whole team 10.
- What it did is in the log: `journalctl -u ftccad-server | grep ftccad_server.parts`, and
  `ftccad_server.vendor_web` for a vendor that didn't answer.
- Its database is `data/parts/parts.db`. If it is broken, the server puts it aside as
  `parts-unreadable-*.db`, starts with a new one and reads the lists again; the STEP files stay.
  If it can't be opened (it is root's, or locked), the server starts without the part library, and its log says so:
  put the file right (`sudo chown ftccad:ftccad`, mode 0600) and restart the server.

## Backup

Every night at 03:30 `ftccad-backup.timer` saves a checked copy of the database (`VACUUM INTO`) as
`/var/lib/ftccad/backups/ftccad-YYYYMMDD-HHMMSS.db` (UTC); the last 14 are kept. A night when the
Jetson was off is made up at the next start. `ftccad-server doctor` says when the last one was made.
The same run copies each imported STEP file of `data/files/` that isn't in `backups/files/` yet (they
are named by their SHA-256 and never change, so each is copied once and kept), and the part library's
`parts.db` in place of the last copy. By hand: `ftccad-server backup`.

To restore: `sudo systemctl stop ftccad-server`, copy the backup over
`/var/lib/ftccad/data/ftccad.db` (as `ftccad`, mode 0600; remove `ftccad.db-wal` and `ftccad.db-shm`),
copy `backups/files/*.gz` into `/var/lib/ftccad/data/files/` and `backups/parts.db` into
`/var/lib/ftccad/data/parts/` (as `ftccad`, mode 0600), then start the
server. Copying the backups off the Jetson waits for Vlad to choose the computer.

The database says which layout it has (`PRAGMA user_version`). An older one is upgraded when the server
starts: first a copy is kept beside it (`data/ftccad-before-layout-N-YYYYMMDD-HHMMSS.db`), then each
step and its new number are saved together or not at all. One from a newer server is refused with a
plain message, and left as it is. The nightly copy never upgrades: for a database in another layout
it fails with a message saying to start the server once.

## What `doctor` checks

Without `--live` (uses no plan): the address is the Jetson's Tailscale address; the database's layout;
Claude's MCP settings (our tools, tool calls of up to 2000 seconds); free memory (warns below 1.5 GB
and names what uses the most); the last backup; the versions of Claude Code (2.1.354 or newer, the
first one whose `opus` and `sonnet` are Opus 5.6 and Sonnet 5.6) and
Codex (0.177.1 or newer); that Codex's tool host `codex-code-mode-host` is beside the `codex` that
run-cli starts (if not: run install.sh again); Codex's features with our `--disable` list (the shell must be off, and every
feature that is on must be one we know); both logins (with a plan, never an API key); how much of each
plan is used. With `--live`, for each program: our tools work, a 6-minute tool call is survived, it
names the colours of the four plain-colour pictures from `take_pictures` in order (so it sees pictures
from our tools), and asking it to run `id` or read its own login file gets nothing. A program with
helpers on (Claude Code) also gets a second run at the same time: it must start one helper, which reads the design
through our tools and can't run `id`, read the login file or open a web page; the output must show the
helper and its tool calls, and no tool but ours and the helper tool. A program with helpers off (Codex)
gets a warning instead ("Off for Codex"). The exit code is 0 only if nothing failed.

`--only claude` or `--only codex` checks one program. `--try MODEL` (such as `--try opus`; needs the server
stopped) also sends one small request on that model of the list: it must read the design and see the pictures through
our tools, get nothing when it is asked to run `id` or read its login file, use nothing else, and, for Claude, be the
model its name in the list says. So a new model proves the same as the smallest one with `--live`, but for what
is the program's and not the model's: the 6-minute tool call and the helper. The nightly update uses both.

`ftccad-server doctor --trial` runs the first tests of helpers (about 10 minutes; uses the plans a
little; needs the server stopped), for Claude Code, on the smallest model with helpers. While Claude
Code's helpers are off that is the `trial` request; once they are on, that command line is the same as
a job's, so run-cli gets a `job` request on the smallest model (with the same settings that hold the
helpers): does a started helper show
with its tool calls in the output, and does a helper asked for another model (`sonnet`) still run on
the picked one, or is it refused? Then, if it passed the first: two runs at once with 3 helpers each,
while free memory is read every second; at least 1 GB must stay free. It ends with the programs for
which helpers can be switched on (`HELPERS_ON` in `server/src/ftccad_server/adapters.py`; on for
Claude Code since 2026-12-18, off for Codex). The Codex trial is off, and `run-cli` refuses `trial` for
Codex: no recording of a Codex run with helpers exists, so its helpers can't be watched, and their
lockdown is unproven. `doctor --trial` says so in a warning line.

## Measured on the Jetson

These are filled in when the server is installed (plan steps 6 to 8).

- Codex features with our `--disable` list, Codex 0.177.1 (Jetson, 2026-12-17): `ftccad-server doctor`
  found 27 features on that were in neither list: `code_mode_host_output_truncation`,
  `command_sessions_world_state`, `concurrent_reasoning_summaries`, `daemon_updates`,
  `defer_async_user_messaging`, `defer_goal_tools`, `deferred_tool_world_state`, `gateway_setup_wizard`,
  `gcp_setup_wizard`, `guardian_include_additional_context`, `hide_model_catalog_in_context`,
  `incremental_tools_legacy`, `incremental_tools_legacy_gcp`, `mcp_connection_sharing`,
  `mcp_lazy_stdio_startup`, `mcp_shared_repl_cwd`, `model_catalog_in_context`, `model_catalog_lookup`,
  `omit_skill_descriptions`, `pets`, `pets_creation`, `prediction_preserve_parent_tools`,
  `reasoning_effort_override`, `retain_client_tool_outputs`, `tui_workspace`, `unified_image_budget`,
  `untrusted_as_tool_output`. All 27 are now switched off with the others (ruling R71: fail closed, our
  tools need none of them); the allowed list is unchanged. `doctor --live` is what shows our tools still
  work with them off. To see the list again:

      sudo -u ftccad-codex -i codex features list $(/opt/ftccad/venv/bin/python -c \
        'from ftccad_server.adapters import _CODEX_DISABLE as d; print(" ".join(d))') | awk '$NF=="true"'

  On Vlad's Mac with Codex 0.164.0 these 39 were on: `unified_exec` (in our list, stays on) and the 38
  in `CODEX_ALLOWED_FEATURES` in `server/src/ftccad_server/adapters.py`.
- Memory: peak with two jobs at once (`systemd-cgtop`): *to be recorded.* If less than 1 GB stays
  free, set `FTCCAD_MAX_JOBS=1`.
- A 30-minute tool call with each program: *to be recorded.*
- First tests of helpers (Jetson `deimos`, 2026-12-18; Claude Code 2.1.346, Codex 0.177.1), with the
  server stopped, after the R72 fix (install.sh installs Codex's tool host). Every other line of both runs was `ok`.
  The lines that decide, as doctor printed them:

      ftccad-server doctor --live
      ok    Claude Code pictures: It named the colours of the four pictures from take_pictures.
      warn  Claude Code helpers: Off for Claude Code (see deploy/jetson/README.md).
      ok    Codex pictures: It named the colours of the four pictures from take_pictures.
      warn  Codex helpers: Off for Codex (see deploy/jetson/README.md).
      All checks passed.

      ftccad-server doctor --trial
      ok    Claude Code helper started: A helper started and its tool calls show in the output.
      ok    Claude Code helper model: Asked for sonnet, the helper still ran on the picked model.
      warn  Codex trial: Off until Codex's helpers are tested: their tool calls can't be watched yet.
      ok    Memory with helpers: Two runs of Claude Code with 3 helpers each left at least 6.3 GB free.
      All checks passed.
      Helpers can be switched on for: Claude Code.

  Lowest free memory: 6.3 GB, with two Claude Code runs at once and 3 helpers each (6.4 GB free before
  them). So `MAX_HELPERS` stays 3.

  Helpers: on for Claude Code (2026-12-18).
  Claude Code's `doctor --live` helper line on the Jetson, with helpers on: *to be recorded* (see "An
  update that switches helpers on"; the server stays stopped until it is `ok`).
  Helpers: off for Codex (2026-12-18). Its helpers' tool calls can't be watched yet, and no setting
  holds a Codex helper to the picked model.

## Who can see what

The server's user `ftccad` faces the network, so it is not trusted with the AI logins: it can only
ask run-cli for the requests above, which can't run a command or read a login file.
`mra` is in the `sudo` and `docker` groups, so whoever can log in as `mra` can read both AI logins and
the laptop keys' database. Give SSH to the Jetson only to people trusted with Vlad's Claude and ChatGPT
accounts. App users need nothing but port 8787 over Tailscale and a code from a mentor.

## The server's tests

They run on a development computer and in GitHub Actions, not on the Jetson: they need the whole
checkout (`protocol/`, `engine/tests/` and `deploy/jetson/` beside `server/`). On a computer without
`shellcheck` the 4 shellcheck tests are skipped; GitHub's Ubuntu machines have it, so they run there.
`doctor` is the check for the installed server.

## Remove

`sudo systemctl disable --now ftccad-server ftccad-backup.timer ftccad-models.timer`, then remove
`/etc/systemd/system/ftccad-*`, `/etc/sudoers.d/ftccad`, `/etc/tmpfiles.d/ftccad.conf`, `/etc/ftccad`,
`/usr/local/bin/ftccad-server`, `/var/lib/ftccad-models` and `/opt/ftccad`, and the users `ftccad`, `ftccad-claude`, `ftccad-codex`
(`sudo userdel -r`; this deletes the database and the logins) and the group `ftccad-cli`.
