#!/usr/bin/env bash
# Engine library for every factory script (any line). Scripts keep the books; agents do the thinking.
# A line adds its own helpers in factory/bin/lib-line.sh, sourced at the end.
set -Eeuo pipefail
# Orca runs bots with a minimal PATH: add Homebrew to get gh.
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
# errors.log is written through `factory log-error`, which holds the log's lock (#19); the plain append is for a failure before
# FACTORY_DIR is set below, or when that command itself fails.
# shellcheck disable=SC2154 # rc and msg are assigned inside the trap string itself
trap 'rc=$?; msg="factory: error $rc at ${BASH_SOURCE[0]##*/}:$LINENO: $BASH_COMMAND"; echo "$msg" >&2; { [ -n "${FACTORY_DIR:-}" ] && "$FACTORY_DIR/bin/factory" log-error "$msg" >/dev/null 2>&1; } || echo "$(date -u +%FT%TZ) $msg" >> "${STATE_DIR:-/tmp}/logs/errors.log" 2>/dev/null' ERR
command -v gh >/dev/null || { echo "factory: gh not found" >&2; exit 1; }
FACTORY_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
REPO_ROOT="$(cd "$FACTORY_DIR/.." && pwd -P)"
# In a variable first: `eval "$(...)"` would go on after a failure, even with `set -e`.
settings="$("$FACTORY_DIR/bin/factory" settings --shell)" || exit 1
eval "$settings"
COMMON_DIR="$(git -C "$REPO_ROOT" rev-parse --path-format=absolute --git-common-dir)"
STATE_DIR="$COMMON_DIR/factory"
mkdir -p "$STATE_DIR/logs"

die() { echo "factory: $*" >&2; exit 1; }
# Digest issue: the saved number (FACTORY_DIGEST_ISSUE in project.env) if that issue is still open, else the lowest open issue labeled
# factory:digest. Reads REST (consistent at once), not Search, which can lag a few seconds after an issue is created. Prints the number, empty if none; fails if gh fails.
digest_issue() {
	local n="${FACTORY_DIGEST_ISSUE:-}"
	if [ -n "$n" ] && [ "$(gh api "repos/$FACTORY_REPO/issues/$n" --jq .state 2>/dev/null)" = open ]; then echo "$n"; return 0; fi
	gh api "repos/$FACTORY_REPO/issues?state=open&labels=factory:digest&per_page=100" --jq '[.[]|select(.pull_request|not)|.number]|min // empty'
}

log_run() { # station ref result [rounds] [note]: one line of the bot run log standard (factory/spec/), written by
	# `factory log-run`, which also holds the table of shared words (factory/py/factory/runlog.py).
	"$FACTORY_DIR/bin/factory" log-run "$1" "$2" "$3" "${4:-0}" "${5:-}"
}

# The line's own helpers (PRs, lanes, dependencies...).
# shellcheck source=/dev/null
[ ! -f "$FACTORY_DIR/bin/lib-line.sh" ] || . "$FACTORY_DIR/bin/lib-line.sh"
