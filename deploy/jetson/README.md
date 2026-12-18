# The FTC CAD server on the Jetson

The server runs the AI programs (Claude Code and Codex) for the FTC CAD app. It lives on the Jetson
`deimos` (Ubuntu 22.04, aarch64) and the laptops reach it over Tailscale only.

## What gets installed

| What | Where |
|---|---|
| User `ftccad`: runs the server. No password, no login shell. | home `/var/lib/ftccad`; database in `data/`, nightly copies in `backups/` |
| Users `ftccad-claude` and `ftccad-codex`: each runs one AI program and keeps its login. No password. | `/var/lib/ftccad-claude`, `/var/lib/ftccad-codex` |
| Python 3.12 (its own, by `uv`), the server's venv, `uv`, Codex, Claude Code (updates off) | `/opt/ftccad` (owned by root, so the programs can't change themselves) |
| Settings | `/etc/ftccad/ftccad.env`, `/etc/ftccad/claude-mcp.json` |
| The rule that lets `ftccad` start and stop the two programs, and nothing else | `/etc/sudoers.d/ftccad` |
| Services: the server, the nightly copy | `ftccad-server.service`, `ftccad-backup.timer` |
| The command `ftccad-server` | `/usr/local/bin/ftccad-server` |

It does not touch docker, the desktop, Tailscale's settings or the system's Python. The versions it
downloads, and their SHA-256, are pinned in `versions.env`; each download must match both the
checksum published with it and the pinned one. Claude Code comes from its versioned download
(`downloads.claude.ai/claude-code-releases/VERSION/linux-arm64/claude`), not from Anthropic's
`install.sh`, which always takes the newest version. The install needs the internet (GitHub, PyPI,
downloads.claude.ai) and about 800 MB of disk.

How a job runs: the server (user `ftccad`) starts
`sudo -u ftccad-claude /opt/ftccad/bin/run-cli JOB claude claude ...`. `run-cli` checks that it is
asked for exactly that program as that user, writes its process id to `/run/ftccad/JOB.pid`, and
becomes the program, in an empty folder it can't write to (`/opt/ftccad/empty/claude`), with nothing
of the environment but the job's token and the two time limits: no paid API key can reach it. To stop
a job the server runs `stop-cli JOB` the same way, which ends the program and everything it started.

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

7. Let a laptop in. The key is shown once; type it into the app's Settings with the address.

       ftccad-server add-laptop "Sam's laptop"

   `ftccad-server remove-laptop "Sam's laptop"` makes that key stop working.

## Every day

- Is it running? `systemctl status ftccad-server`. Its log: `journalctl -u ftccad-server -e`.
- A health check that uses no plan: `ftccad-server doctor`. `--live` needs the server stopped
  (`sudo systemctl stop ftccad-server`), because it uses the same port for the tools.
- Settings are in `/etc/ftccad/ftccad.env` (`FTCCAD_MAX_JOBS` is how many jobs run at once).
  After a change: `sudo systemctl restart ftccad-server`.
- Update: bring the new code over (as in step 1), then `./install.sh --plan` and `sudo ./install.sh`.
  It installs the new server and restarts it if it was running. New versions of the programs: change
  the version and its SHA-256 in `versions.env`, then the same.
  After Codex changes, run `ftccad-server doctor`: it fails if a new Codex feature is on that we
  don't know (see below).

## Backup

Every night at 03:30 `ftccad-backup.timer` saves a checked copy of the database (`VACUUM INTO`) as
`/var/lib/ftccad/backups/ftccad-YYYYMMDD-HHMMSS.db` (UTC); the last 14 are kept. A night when the
Jetson was off is made up at the next start. `ftccad-server doctor` says when the last one was made.
By hand: `ftccad-server backup`.

To restore: `sudo systemctl stop ftccad-server`, copy the backup over
`/var/lib/ftccad/data/ftccad.db` (as `ftccad`, mode 0600; remove `ftccad.db-wal` and `ftccad.db-shm`),
start the server. Copying the backups off the Jetson waits for Vlad to choose the computer.

The database says which layout it has (`PRAGMA user_version`). An older one is upgraded when the server
starts; one from a newer server is refused with a plain message, and left as it is.

## What `doctor` checks

Without `--live` (uses no plan): the address is the Jetson's Tailscale address; the database's layout;
Claude's MCP settings (our tools, tool calls of up to 2000 seconds); free memory (warns below 1.5 GB
and names what uses the most); the last backup; the versions of Claude Code (2.1.346 or newer) and
Codex (0.177.1 or newer); Codex's features with our `--disable` list (the shell must be off, and every
feature that is on must be one we know); both logins (with a plan, never an API key); how much of each
plan is used. With `--live`, for each program: our tools work, a 6-minute tool call is survived, and
asking it to run `id` or read its own login file gets nothing. The exit code is 0 only if nothing failed.

## Measured on the Jetson

These are filled in when the server is installed (plan steps 6 to 8).

- Codex features that stay on with our `--disable` list, Codex 0.177.1: *to be recorded.* Get them with

      sudo -u ftccad-codex -i codex features list $(/opt/ftccad/venv/bin/python -c \
        'from ftccad_server.adapters import _CODEX_DISABLE as d; print(" ".join(d))') | awk '$NF=="true"'

  On Vlad's Mac with Codex 0.164.0 these 39 were on: `unified_exec` (in our list, stays on) and the 38
  in `CODEX_ALLOWED_FEATURES` in `server/src/ftccad_server/adapters.py`.
- Memory: peak with two jobs at once (`systemd-cgtop`): *to be recorded.* If less than 1 GB stays
  free, set `FTCCAD_MAX_JOBS=1`.
- A 30-minute tool call with each program: *to be recorded.*

## Who can see what

`mra` is in the `sudo` and `docker` groups, so whoever can log in as `mra` can read both AI logins and
the laptop keys' database. Give SSH to the Jetson only to people trusted with Vlad's Claude and ChatGPT
accounts. App users need nothing but port 8787 over Tailscale and a laptop key.

## The server's tests

They run on a development computer and in GitHub Actions, not on the Jetson: they need the whole
checkout (`protocol/`, `engine/tests/` and `deploy/jetson/` beside `server/`). On a computer without
`shellcheck` the 4 shellcheck tests are skipped; GitHub's Ubuntu machines have it, so they run there.
`doctor` is the check for the installed server.

## Remove

`sudo systemctl disable --now ftccad-server ftccad-backup.timer`, then remove
`/etc/systemd/system/ftccad-*`, `/etc/sudoers.d/ftccad`, `/etc/tmpfiles.d/ftccad.conf`, `/etc/ftccad`,
`/usr/local/bin/ftccad-server` and `/opt/ftccad`, and the users `ftccad`, `ftccad-claude`, `ftccad-codex`
(`sudo userdel -r`; this deletes the database and the logins) and the group `ftccad-cli`.
