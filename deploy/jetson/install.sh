#!/bin/bash
# Installs or updates the FTC CAD server on the Jetson (Ubuntu 22.04, aarch64, systemd, Tailscale).
# Run it from this folder of the checkout:
#
#     ./install.sh --plan    shows what it would change, and changes nothing
#     sudo ./install.sh      does it; safe to run again: what is already right is left alone
#
# It never touches docker, the desktop, Tailscale's settings or the system's Python. The pinned
# versions of what it downloads are in versions.env. A newer Claude Code that the nightly update of the models
# (ftccad-models.timer) has installed stays. See README.md for what comes after it.
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
REPO=$(cd "$HERE/../.." && pwd)
# shellcheck source=versions.env
. "$HERE/versions.env"

# ---- places (the tests replace this block) ----
OPT=/opt/ftccad
ETC=/etc/ftccad
SUDOERS=/etc/sudoers.d/ftccad
UNITS=/etc/systemd/system
TMPFILES=/etc/tmpfiles.d/ftccad.conf
LINK=/usr/local/bin/ftccad-server
HOME_SERVER=/var/lib/ftccad
HOME_CLAUDE=/var/lib/ftccad-claude
HOME_CODEX=/var/lib/ftccad-codex
MODELS_STATE=/var/lib/ftccad-models
# ---- end of places ----

BIN=$OPT/bin
UV=$OPT/uv/$UV_VERSION/uv
PYTHONS=$OPT/python
VENV=$OPT/venv
SOURCE_STAMP=$VENV/ftccad-source.sha256
# The server's packages from PyPI, each with its version and SHA-256 (ruling R70), and setuptools, which
# only builds the server itself. How to make them again is in each file's first lines.
LOCK=$REPO/server/requirements-jetson.lock
BUILD_LOCK=$REPO/server/requirements-jetson-build.lock
CODEX_DIR=$OPT/codex/$CODEX_VERSION
CODEX_CURRENT=$OPT/codex/current
CLAUDE_DIR=$OPT/claude/$CLAUDE_VERSION
CLAUDE_CURRENT=$OPT/claude/current
EMPTY=$OPT/empty
ENV_FILE=$ETC/ftccad.env
MCP_FILE=$ETC/claude-mcp.json
DATA=$HOME_SERVER/data
BACKUPS=$HOME_SERVER/backups
CLAUDE_SETTINGS=$HOME_CLAUDE/.claude/settings.json

UV_ASSET=uv-aarch64-unknown-linux-gnu
UV_URL=https://github.com/astral-sh/uv/releases/download/$UV_VERSION/$UV_ASSET.tar.gz
CODEX_ASSET=codex-aarch64-unknown-linux-musl
CODEX_URL=https://github.com/openai/codex/releases/download/rust-v$CODEX_VERSION/$CODEX_ASSET.tar.gz
# Codex calls tools through this program, a separate file of the same release, which it starts from the
# folder its own file is in (ruling R72). Without it Codex runs but can't call our tools.
CODEX_HOST_ASSET=codex-code-mode-host-aarch64-unknown-linux-musl
CODEX_HOST_URL=https://github.com/openai/codex/releases/download/rust-v$CODEX_VERSION/$CODEX_HOST_ASSET.tar.gz
CODEX_RELEASE=https://api.github.com/repos/openai/codex/releases/tags/rust-v$CODEX_VERSION
# The versioned download that Anthropic's own installer uses; that installer always takes the newest
# version, so it is not used. The manifest has the SHA-256 of each platform's file.
CLAUDE_BASE=https://downloads.claude.ai/claude-code-releases/$CLAUDE_VERSION
CLAUDE_URL=$CLAUDE_BASE/linux-arm64/claude

PLAN=0
case "${1:-}" in
    --plan) PLAN=1 ;;
    "") ;;
    *)
        echo "usage: ./install.sh --plan    or    sudo ./install.sh" >&2
        exit 2
        ;;
esac

say() { printf '%s\n' "$*"; }
die() {
    printf 'install.sh: %s\n' "$*" >&2
    exit 1
}

if [ $PLAN = 0 ] && [ "$(id -u)" != 0 ]; then
    die "run it with sudo: sudo ./install.sh   (./install.sh --plan only shows what it would do)"
fi

# ---- before anything: is this the right computer? ----

PROBLEMS=0
problem() {
    say "  STOP    $1"
    PROBLEMS=$((PROBLEMS + 1))
}

say "FTC CAD server: install.sh$([ $PLAN = 1 ] && echo ' --plan (nothing is changed)')"
say ""
say "This computer:"
[ "$(uname -s)" = Linux ] || problem "This is not Linux."
[ "$(uname -m)" = aarch64 ] || problem "This is not an aarch64 computer; the downloads are for the Jetson."
for tool in systemctl tailscale curl tar sha256sum visudo useradd getent ss install runuser flock gpgv; do
    command -v "$tool" >/dev/null || problem "The program $tool is missing."
done
TAILSCALE_IP=
if command -v tailscale >/dev/null; then
    TAILSCALE_IP=$(tailscale ip -4 2>/dev/null | head -n 1) || TAILSCALE_IP=
fi
if [ -n "$TAILSCALE_IP" ]; then
    say "  ok      Tailscale address $TAILSCALE_IP"
else
    problem "Tailscale has no address for this computer: is it on and logged in?"
fi
if command -v ss >/dev/null && ! systemctl is-active --quiet ftccad-server 2>/dev/null; then
    for port in 8787 8788; do
        if [ -n "$(ss -ltnH "sport = :$port" 2>/dev/null)" ]; then
            problem "Port $port is used by another program."
        fi
    done
fi
# A service user can't make root work through a link: what is done in its folders is done as that user,
# and a link where install.sh expects a folder or file of its own stops the install before any change.
for path in "$HOME_SERVER" "$DATA" "$BACKUPS" "$HOME_CLAUDE" "$HOME_CLAUDE/.local" "$HOME_CLAUDE/.local/bin" \
    "$HOME_CLAUDE/.claude" "$CLAUDE_SETTINGS" "$HOME_CODEX" "$HOME_CODEX/.local" "$HOME_CODEX/.local/bin" \
    "$HOME_CODEX/.codex"; do
    if [ -L "$path" ]; then
        problem "$path is a link. A service user may have made it to reach other files: look at it before installing."
    fi
done
if [ $PLAN = 1 ] && [ "$(id -u)" != 0 ]; then
    say "  note    Not run as root: what only root can see is listed as a change, even if it is already right."
fi
if [ $PLAN = 0 ] && [ $PROBLEMS -gt 0 ]; then
    die "nothing was changed; fix what is listed above first."
fi
# The nightly update of the models (server/src/ftccad_server/switch.py) and this script never work at the same time.
# switch.json: something may have to be put back. start.json: the server may have to be started.
if [ -e "$MODELS_STATE/switch.json" ] || [ -e "$MODELS_STATE/start.json" ]; then
    if [ $PLAN = 1 ]; then
        say "  change  an update of the models that was cut off is put back first"
    else
        "$VENV/bin/python" -I -m ftccad_server.update --recover all ||
            die "an update of the models is not finished (see above); nothing was changed."
    fi
fi
if [ $PLAN = 0 ] && [ -d "$MODELS_STATE" ]; then
    (umask 077 && : >>"$MODELS_STATE/lock")
    exec 9>"$MODELS_STATE/lock"
    flock -n 9 || die "an update of the models is being checked now; nothing was changed. Try again in about 10 minutes."
    chmod 0600 "$MODELS_STATE/lock" # one from before too: whoever can read it could hold the lock
fi
WORK= # the downloads and other temporary files; gone when install.sh ends, however it ends
if [ $PLAN = 0 ]; then
    WORK=$(mktemp -d)
    trap 'rm -rf "$WORK"' EXIT
fi

# ---- the steps ----

CHANGES=0
# step "what" CHECK ACTION [ARGUMENTS...]: CHECK says whether it is already so, ACTION makes it so.
step() {
    local what=$1 check=$2 action=$3
    shift 3
    if "$check" "$@"; then
        say "  ok      $what"
    elif [ $PLAN = 1 ]; then
        say "  change  $what"
        CHANGES=$((CHANGES + 1))
    else
        say "  doing   $what"
        "$action" "$@"
        CHANGES=$((CHANGES + 1))
    fi
}

# USER COMMAND...: in the service users' folders root does nothing itself, so a link there can't
# make root change something elsewhere.
as_user() {
    local user=$1
    shift
    (cd / && runuser -u "$user" -- "$@")
}
# user NAME HOME SHELL
has_user() { getent passwd "$1" >/dev/null 2>&1; }
add_user() {
    # --system: no password (locked), so nobody can log in as it; only root and sudo can be it.
    useradd --system --create-home --home-dir "$2" --shell "$3" --user-group "$1"
}
# USER HOME: the home is its user's alone, also if something changed it since the last run.
home_mode_ok() { [ -d "$2" ] && [ ! -L "$2" ] && [ "$(stat -c '%a %U' "$2" 2>/dev/null)" = "750 $1" ]; }
home_mode() {
    as_user "$1" chmod 0750 "$2"
}
# USER DIR MODE: a folder in a service user's home, made by that user.
user_dir_ok() { [ -d "$2" ] && [ ! -L "$2" ] && [ "$(stat -c '%a %U' "$2" 2>/dev/null)" = "$3 $1" ]; }
user_dir() {
    as_user "$1" mkdir -p "$2"
    as_user "$1" chmod "$3" "$2"
}
# DIR MODE OWNER:GROUP
dir_ok() { [ -d "$1" ] && [ ! -L "$1" ] && [ "$(stat -c '%a %U:%G' "$1" 2>/dev/null)" = "$2 $3" ]; }
make_dir() { install -d -m "$2" -o "${3%:*}" -g "${3#*:}" "$1"; }
# SOURCE TARGET MODE OWNER:GROUP
file_ok() { [ -f "$2" ] && cmp -s "$1" "$2" && [ "$(stat -c '%a %U:%G' "$2" 2>/dev/null)" = "$3 $4" ]; }
put_file() { install -m "$3" -o "${4%:*}" -g "${4#*:}" "$1" "$2"; }
exists() { [ -e "$1" ]; }
put_env() { put_file "$HERE/ftccad.env" "$ENV_FILE" 644 root:root; }
links_to() { [ "$(readlink "$1" 2>/dev/null)" = "$2" ]; }
ln_link() { ln -sfn "$2" "$1"; }

check_sha256() { # FILE PUBLISHED PINNED: both must be the file's SHA-256
    local got
    got=$(sha256sum "$1" | cut -d' ' -f1)
    [ "$got" = "$2" ] || die "the SHA-256 of $(basename "$1") is $got, not $2 as published: not installed."
    [ "$got" = "$3" ] || die "the SHA-256 of $(basename "$1") is $got, not $3 as pinned in versions.env: not installed."
    say "          SHA-256 checked: $got"
}

# URL FILE [MB]: every download of this script. It ends at the limit (20 MB if none is given) while the data comes:
# before 8.4.0 curl keeps none of its own if the size is not told first, and Ubuntu 22.04 has 7.81.
download() {
    curl -fsSL "$1" | head -c "$((${3:-20} * 1000000))" >"$2"
}

uv_ok() { [ -x "$UV" ] && [[ "$("$UV" --version 2>/dev/null)" == "uv $UV_VERSION "* ]]; }
get_uv() {
    local tmp=$WORK/uv
    mkdir "$tmp"
    download "$UV_URL" "$tmp/uv.tar.gz" 200
    download "$UV_URL.sha256" "$tmp/uv.sha256"
    check_sha256 "$tmp/uv.tar.gz" "$(cut -d' ' -f1 "$tmp/uv.sha256")" "$UV_SHA256"
    tar -xzf "$tmp/uv.tar.gz" -C "$tmp"
    install -D -m 0755 -o root -g root "$tmp/$UV_ASSET/uv" "$UV"
}

# No config file is read, no cache is kept, and Python's own links go to $PYTHONS/bin, not /root/.local/bin.
uv_env() { env UV_NO_CONFIG=1 UV_PYTHON_INSTALL_DIR="$PYTHONS" UV_PYTHON_BIN_DIR="$PYTHONS/bin" UV_NO_CACHE=1 UV_PYTHON_PREFERENCE=only-managed "$@"; }
python_ok() {
    [ -x "$VENV/bin/python" ] &&
        [ "$("$VENV/bin/python" -c 'import sys; print("%d.%d.%d" % sys.version_info[:3])' 2>/dev/null)" = "$PYTHON_VERSION" ]
}
make_venv() {
    uv_env "$UV" python install "$PYTHON_VERSION"
    rm -rf "$VENV"
    uv_env "$UV" venv --python "$PYTHON_VERSION" "$VENV"
    chmod -R a+rX "$PYTHONS" "$VENV"
}

source_hash() {
    (cd "$REPO/server" && find src pyproject.toml requirements-jetson.lock requirements-jetson-build.lock -type f ! -path '*/__pycache__/*' ! -path '*.egg-info/*' ! -name '*.pyc' | LC_ALL=C sort |
        xargs sha256sum | sha256sum | cut -d' ' -f1)
}
server_ok() { [ -f "$SOURCE_STAMP" ] && [ "$(cat "$SOURCE_STAMP")" = "$(source_hash)" ]; }
install_server() {
    # First: the sync below removes the installed server, so until it is back no stamp may say it is there.
    rm -f "$SOURCE_STAMP"
    local tmp=$WORK/server # built from a copy: a build leaves files that root would own in the checkout
    mkdir "$tmp"
    cp -R "$REPO/server/src" "$REPO/server/pyproject.toml" "$tmp/"
    # The venv gets exactly the packages in the lock, each checked against its SHA-256; any other goes.
    uv_env "$UV" pip sync --python "$VENV/bin/python" --require-hashes --only-binary :all: "$LOCK"
    # Then the server itself, without packages of its own, built with the locked and checked setuptools.
    uv_env "$UV" pip install --python "$VENV/bin/python" --no-deps --build-constraints "$BUILD_LOCK" \
        --require-build-hashes --reinstall-package ftccad-server "$tmp"
    uv_env "$UV" pip check --python "$VENV/bin/python" || die "the server's packages do not fit together: is $LOCK up to date?"
    source_hash >"$SOURCE_STAMP"
    chmod -R a+rX "$VENV"
}

codex_ok() { [ -x "$CODEX_DIR/codex" ] && [ -x "$CODEX_DIR/codex-code-mode-host" ] && links_to "$CODEX_CURRENT" "$CODEX_VERSION"; }
# ASSET URL PINNED: one file of Codex's release, checked against GitHub's digest and versions.env, and
# unpacked in $WORK/codex; the program in it must be a plain file of the asset's name.
get_codex_file() {
    local tmp=$WORK/codex want
    download "$2" "$tmp/$1.tar.gz" 1000
    want=$("$VENV/bin/python" -c '
import json, sys
name = sys.argv[1]
for asset in json.load(open(sys.argv[2])).get("assets", []):
    if asset.get("name") == name and str(asset.get("digest", "")).startswith("sha256:"):
        print(asset["digest"][7:])' "$1.tar.gz" "$tmp/release.json") || want=
    [ -n "$want" ] || die "GitHub gave no SHA-256 for $1.tar.gz: not installed."
    check_sha256 "$tmp/$1.tar.gz" "$want" "$3"
    tar -xzf "$tmp/$1.tar.gz" -C "$tmp" "$1" || die "$1.tar.gz holds no file $1: not installed."
    if [ -L "$tmp/$1" ] || [ ! -f "$tmp/$1" ]; then
        die "$1 in $1.tar.gz is not a plain file: not installed."
    fi
}
get_codex() {
    mkdir "$WORK/codex"
    # GitHub keeps a digest for each file of a release.
    download "$CODEX_RELEASE" "$WORK/codex/release.json" || die "GitHub did not say what Codex $CODEX_VERSION's files are: not installed."
    # Both files are checked before either is installed.
    get_codex_file "$CODEX_ASSET" "$CODEX_URL" "$CODEX_SHA256"
    get_codex_file "$CODEX_HOST_ASSET" "$CODEX_HOST_URL" "$CODEX_HOST_SHA256"
    install -D -m 0755 -o root -g root "$WORK/codex/$CODEX_ASSET" "$CODEX_DIR/codex"
    install -D -m 0755 -o root -g root "$WORK/codex/$CODEX_HOST_ASSET" "$CODEX_DIR/codex-code-mode-host"
    ln -sfn "$CODEX_VERSION" "$CODEX_CURRENT"
}
# USER HOME PROGRAM: the program in the user's ~/.local/bin, for `sudo -u USER -i` (the login).
link_for_login() {
    as_user "$1" mkdir -p "$2/.local/bin"
    as_user "$1" ln -sfn "$OPT/$3/current/$3" "$2/.local/bin/$3"
}
login_link_ok() { links_to "$2/.local/bin/$3" "$OPT/$3/current/$3"; }

claude_settings_ok() { [ -f "$CLAUDE_SETTINGS" ] && grep -q '"DISABLE_AUTOUPDATER": *"1"' "$CLAUDE_SETTINGS"; }
claude_settings() {
    as_user ftccad-claude mkdir -p "$HOME_CLAUDE/.claude"
    as_user ftccad-claude chmod 0700 "$HOME_CLAUDE/.claude"
    as_user ftccad-claude "$VENV/bin/python" -I - "$CLAUDE_SETTINGS" <<'PY'
import json, os, sys
path = sys.argv[1]
settings = json.load(open(path)) if os.path.exists(path) else {}
settings.setdefault("env", {})["DISABLE_AUTOUPDATER"] = "1"   # the version stays the tested one
with open(path, "w") as file:
    json.dump(settings, file, indent=2)
PY
    as_user ftccad-claude chmod 0600 "$CLAUDE_SETTINGS"
}
# VERSION PINNED: is it a version, newer than the pinned one, and there? Then the nightly update installed it.
newer_claude() {
    [[ "$1" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] && [ "$1" != "$2" ] && [ -x "$OPT/claude/$1/claude" ] &&
        [ "$(printf '%s\n' "$1" "$2" | sort -V | tail -n 1)" = "$1" ]
}
claude_ok() { [ -x "$CLAUDE_DIR/claude" ] && links_to "$CLAUDE_CURRENT" "$CLAUDE_VERSION"; }
get_claude() {
    local tmp=$WORK/claude want
    mkdir "$tmp"
    download "$CLAUDE_BASE/manifest.json" "$tmp/manifest.json"
    want=$("$VENV/bin/python" -c '
import json, sys
print(json.load(open(sys.argv[1]))["platforms"]["linux-arm64"]["checksum"])' "$tmp/manifest.json") ||
        die "the manifest of Claude Code $CLAUDE_VERSION has no SHA-256 for linux-arm64: not installed."
    download "$CLAUDE_URL" "$tmp/claude" 2000
    check_sha256 "$tmp/claude" "$want" "$CLAUDE_SHA256"
    install -D -m 0755 -o root -g root "$tmp/claude" "$CLAUDE_DIR/claude"
    ln -sfn "$CLAUDE_VERSION" "$CLAUDE_CURRENT"
}

mcp_text() {
    local port
    # shellcheck source=ftccad.env
    port=$(. "$ENV_FILE" && echo "${FTCCAD_MCP_PORT:-8788}")
    "$VENV/bin/python" -c 'import json, sys
from ftccad_server.adapters import claude_mcp_config
print(json.dumps(claude_mcp_config(int(sys.argv[1])), indent=2))' "$port"
}
mcp_ok() { [ -f "$MCP_FILE" ] && [ -x "$VENV/bin/python" ] && [ "$(cat "$MCP_FILE")" = "$(mcp_text 2>/dev/null)" ]; }
write_mcp() {
    mcp_text >"$MCP_FILE"
    chmod 0644 "$MCP_FILE"
}

put_sudoers() {
    local tmp=$WORK/sudoers
    cp "$HERE/ftccad.sudoers" "$tmp"
    visudo -cqf "$tmp" || die "visudo found a mistake in ftccad.sudoers: the old rule (if any) was kept."
    put_file "$tmp" "$SUDOERS" 0440 root:root
}
put_tmpfiles() {
    put_file "$HERE/ftccad.tmpfiles" "$TMPFILES" 0644 root:root
    systemd-tmpfiles --create "$TMPFILES"
}
enabled() { systemctl is-enabled --quiet "$1" 2>/dev/null; }
running() { systemctl is-active --quiet "$1" 2>/dev/null; }
timer_ok() { enabled "$1" && running "$1"; }
enable() { systemctl enable "$1"; }
enable_now() { systemctl enable --now "$1"; }

say ""
say "Users (none of them has a password or can log in by itself):"
step "user ftccad: runs the server; home $HOME_SERVER" has_user add_user ftccad "$HOME_SERVER" /usr/sbin/nologin
step "user ftccad-claude: runs Claude Code and keeps its login; home $HOME_CLAUDE" \
    has_user add_user ftccad-claude "$HOME_CLAUDE" /bin/bash
step "user ftccad-codex: runs Codex and keeps its login; home $HOME_CODEX" \
    has_user add_user ftccad-codex "$HOME_CODEX" /bin/bash
for user_home in ftccad:"$HOME_SERVER" ftccad-claude:"$HOME_CLAUDE" ftccad-codex:"$HOME_CODEX"; do
    step "${user_home#*:}: its user's alone (0750), set by that user" \
        home_mode_ok home_mode "${user_home%%:*}" "${user_home#*:}"
done

say ""
say "Folders:"
step "$OPT (root, 0755)" dir_ok make_dir "$OPT" 755 root:root
step "$BIN (root, 0755)" dir_ok make_dir "$BIN" 755 root:root
step "$EMPTY (root, 0755)" dir_ok make_dir "$EMPTY" 755 root:root
step "$EMPTY/claude: Claude Code starts in it and can't write to it (root, 0555, empty)" \
    dir_ok make_dir "$EMPTY/claude" 555 root:root
step "$EMPTY/codex: Codex starts in it and can't write to it (root, 0555, empty)" \
    dir_ok make_dir "$EMPTY/codex" 555 root:root
step "$ETC (root, 0755)" dir_ok make_dir "$ETC" 755 root:root
step "$MODELS_STATE: what the nightly update of the models did (root, 0755)" dir_ok make_dir "$MODELS_STATE" 755 root:root
step "$DATA: the database (made by ftccad, 0700)" user_dir_ok user_dir ftccad "$DATA" 700
step "$BACKUPS: the nightly copies (made by ftccad, 0700)" user_dir_ok user_dir ftccad "$BACKUPS" 700
step "$TMPFILES: makes /run/ftccad/claude and /run/ftccad/codex (each its user's alone, 0700) at every start, for run-cli's process ids" \
    file_ok put_tmpfiles "$HERE/ftccad.tmpfiles" "$TMPFILES" 644 root:root

say ""
say "Downloads (pinned in versions.env):"
if [ $PLAN = 1 ]; then
    say "  note    downloads go to a temporary folder in /tmp, which is removed when install.sh ends"
fi
step "uv $UV_VERSION from $UV_URL, checked against its .sha256 file and versions.env, to $UV" uv_ok get_uv
step "Python $PYTHON_VERSION (uv's build, checked by uv) in $PYTHONS (its links in $PYTHONS/bin, none in /root), and the server's own venv $VENV" \
    python_ok make_venv
step "the server from $REPO/server, with its packages from PyPI exactly as in $LOCK (versions and SHA-256 checked), into $VENV (and $SOURCE_STAMP)" \
    server_ok install_server
step "Codex $CODEX_VERSION from $CODEX_URL, and its tool host from $CODEX_HOST_URL, each checked against GitHub's digest and versions.env, to $CODEX_DIR/codex and $CODEX_DIR/codex-code-mode-host, with the link $CODEX_CURRENT" \
    codex_ok get_codex
CLAUDE_NOW=$(readlink "$CLAUDE_CURRENT" 2>/dev/null) || CLAUDE_NOW=
if newer_claude "$CLAUDE_NOW" "$CLAUDE_VERSION"; then
    say "  ok      Claude Code $CLAUDE_NOW is newer than the pinned $CLAUDE_VERSION: the nightly update installed it after its checks, so it is kept"
else
    step "Claude Code $CLAUDE_VERSION from $CLAUDE_URL, checked against its manifest and versions.env, to $CLAUDE_DIR/claude, with the link $CLAUDE_CURRENT" \
        claude_ok get_claude
fi
step "$HOME_CODEX/.local/bin/codex -> $CODEX_CURRENT/codex, for the login (made by ftccad-codex)" \
    login_link_ok link_for_login ftccad-codex "$HOME_CODEX" codex
step "$HOME_CLAUDE/.local/bin/claude -> $CLAUDE_CURRENT/claude, for the login (made by ftccad-claude)" \
    login_link_ok link_for_login ftccad-claude "$HOME_CLAUDE" claude
step "$CLAUDE_SETTINGS: Claude Code does not update itself (env DISABLE_AUTOUPDATER=1; written by ftccad-claude)" \
    claude_settings_ok claude_settings
step "$HOME_CODEX/.codex: Codex's own folder, for its login (made by ftccad-codex, 0700)" \
    user_dir_ok user_dir ftccad-codex "$HOME_CODEX/.codex" 700

say ""
say "Files:"
for script in run-cli stop-cli ftccad-server; do
    step "$BIN/$script (root, 0755)" file_ok put_file "$HERE/$script" "$BIN/$script" 755 root:root
done
step "$ENV_FILE: the settings, FTCCAD_MAX_JOBS=2 (kept as it is if it exists)" exists put_env "$ENV_FILE"
step "$MCP_FILE: Claude Code's way to our tools on 127.0.0.1:8788, tool calls up to 2000 s" mcp_ok write_mcp
step "$LINK -> $BIN/ftccad-server, so that ftccad-server works for every user" \
    links_to ln_link "$LINK" "$BIN/ftccad-server"
say ""
say "Rights:"
step "$SUDOERS (0440, checked with visudo first):" file_ok put_sudoers "$HERE/ftccad.sudoers" "$SUDOERS" 440 root:root
grep -v '^#' "$HERE/ftccad.sudoers" | sed 's/^/            /'

say ""
say "Services:"
for unit in ftccad-server.service ftccad-backup.service ftccad-backup.timer ftccad-models.service ftccad-models.timer; do
    step "$UNITS/$unit" file_ok put_file "$HERE/$unit" "$UNITS/$unit" 644 root:root
done
if [ $PLAN = 0 ]; then
    systemctl daemon-reload # every time: an earlier run may have stopped after changing a unit
fi
step "ftccad-server.service enabled: starts at boot after Tailscale (started only after the logins, see below)" \
    enabled enable ftccad-server.service
step "ftccad-backup.timer enabled and started: a checked copy of the database every night at 03:30, the last 14 kept" \
    timer_ok enable_now ftccad-backup.timer
# Every time it runs: an earlier run may have stopped after installing new files.
if running ftccad-server.service; then
    if [ $PLAN = 1 ]; then
        say "  change  the running server is restarted, so that it uses what is installed now"
    else
        say "  doing   restart the running server"
        systemctl restart ftccad-server.service
    fi
fi
# After the restart: a server from before this update would not understand the question whether a job runs.
step "ftccad-models.timer enabled and started: looks for newer AI models every night at 04:30 (off with FTCCAD_AUTO_UPDATE=0 in $ENV_FILE)" \
    timer_ok enable_now ftccad-models.timer

say ""
if [ $PLAN = 1 ]; then
    say "$CHANGES changes. Nothing has been changed."
    if [ $PROBLEMS -gt 0 ]; then
        say "$PROBLEMS problems (STOP above): install.sh would stop before changing anything."
        exit 1
    fi
    say "To do it: sudo ./install.sh"
    exit 0
fi

say "Installed. The server's address, to type in the app: $TAILSCALE_IP"
say ""
say "Next (see README.md):"
say "  1. Log in Claude Code with Vlad's plan:  sudo -u ftccad-claude -i claude    (then /login, then /exit)"
say "  2. Log in Codex with ChatGPT:            sudo -u ftccad-codex -i codex login --device-auth"
say "  3. Check everything (about 7 minutes):   ftccad-server doctor --live"
say "  4. Start the server:                     sudo systemctl start ftccad-server"
say "  5. Make the first mentor (you):          ftccad-server invite \"NAME\" --role mentor    (prints a code)"
