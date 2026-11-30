#!/usr/bin/env bash
# Bots run from their home (~/.orca/bots/<name>), not inside the repo. This script makes a clean worktree
# from origin/<base branch> for one run and prints its path. Usage: cd "$(<repo>/factory/bin/bot-workspace.sh <station> [<lease>])"
# <lease>: the "<key>:<number>" value from the prompt's "Lease: …" line when Nhịp dispatches the run (#118); the script marks the lease started.
. "$(dirname "$0")/lib.sh"
station="${1:?station}"
[ -z "${2:-}" ] || "$(dirname "$0")/lease.sh" start "$2" >&2 || echo "factory: warning: could not mark lease $2 started" >&2
# Clean old worktrees before the fetch (a full disk breaks the fetch too); a failed cleanup warns and goes on, it does not fail the run.
bash "$(dirname "$0")/bot-cleanup.sh" >&2 || {
	echo "factory: warning: bot-cleanup.sh failed, skipping" >&2
	echo "$(date -u +%FT%TZ) bot-workspace.sh: bot-cleanup.sh failed" >> "$STATE_DIR/logs/errors.log" 2>/dev/null || true
}
git -C "$FACTORY_MAIN_CHECKOUT" fetch -q origin
dir="${FACTORY_MAIN_CHECKOUT}-wt/bot-${station}-$(date +%Y%m%dT%H%M%S)"
git -C "$FACTORY_MAIN_CHECKOUT" worktree add -q --detach "$dir" "origin/$FACTORY_BASE" >&2
# Optional shared build folder (config.sh FACTORY_SHARED_TARGET, e.g. "target" for Rust): the worktree's <name> is a symlink
# to the station's shared folder, so the next run reuses the last build and a removed worktree leaves nothing big behind.
# Parallel runs of one station queue on the build tool's own lock. The project's .gitignore must list `/<name>` (no trailing /).
if [ -n "${FACTORY_SHARED_TARGET:-}" ]; then
	tgt="${FACTORY_MAIN_CHECKOUT}-wt/.targets/${station}"
	mkdir -p "$tgt"
	max_kb=$(( ${FACTORY_TARGET_MAX_GB:-12} * 1024 * 1024 ))
	if [ "$(du -sk "$tgt" 2>/dev/null | cut -f1)" -gt "$max_kb" ]; then
		# Over the cap, wipe the shared build folder, unless a process holds a cargo lock in it (another run is building).
		locks="$(find "$tgt" -maxdepth 2 -name '.cargo*lock' 2>/dev/null)"
		if [ -z "$locks" ] || [ -z "$(xargs lsof -t <<<"$locks" 2>/dev/null)" ]; then
			rm -rf "$tgt" && mkdir -p "$tgt" && echo "factory: shared build folder $tgt was over ${FACTORY_TARGET_MAX_GB:-12}G, wiped" >&2
		fi
	fi
	ln -s "$tgt" "$dir/$FACTORY_SHARED_TARGET"
fi
echo "$dir"
