#!/usr/bin/env bash
# Cleans up bot-* worktrees. Two ways to call it:
#   bot-cleanup.sh <worktree>...  at the end of each run (RUN.md step 5): remove the finished run's worktree now.
#   bot-cleanup.sh                at the start of each run (bot-workspace.sh): sweep every bot-* older than FACTORY_WT_MAX_AGE_HOURS hours,
#                                 a safety net for runs that died midway or skipped step 5.
# Only removes clean worktrees (no uncommitted changes) whose HEAD is already on a remote branch; never removes
# the worktree of a run still going during a sweep. Worktrees that must stay (dirty or unpushed) still lose their build
# folder (FACTORY_SHARED_TARGET, default `target/`) so the disk does not fill. With FACTORY_SHARED_TARGET set, bot-workspace.sh makes it
# as a symlink to the station's shared build folder: removing the worktree only drops the symlink; the shared build stays.
. "$(dirname "$0")/lib.sh"
main="${FACTORY_CLEANUP_MAIN:-$FACTORY_MAIN_CHECKOUT}"
hours="${FACTORY_WT_MAX_AGE_HOURS:-3}"
here="$(pwd -P)"
failed=0

keep_reason() { # dir → prints why it must stay, empty if it can go
	[ -z "$(git -C "$1" status --porcelain)" ] || { echo "uncommitted changes"; return; }
	[ -n "$(git -C "$1" branch -r --contains HEAD 2>/dev/null)" ] || echo "HEAD not pushed to a remote"
}

clean_one() { # dir
	local d="$1" why
	why="$(keep_reason "$d")"
	if [ -n "$why" ]; then
		local t="${FACTORY_SHARED_TARGET:-target}"
		[ -d "$d/$t" ] && rm -rf "${d:?}/$t" && echo "kept $d ($why), removed $t/"
		return 0
	fi
	if git -C "$main" worktree remove --force "$d"; then echo "removed $d"
	elif [ -d "$d" ]; then # still there (e.g. locked): log it for the Medic, go on with the next
		echo "$(date -u +%FT%TZ) bot-cleanup.sh: could not remove $d" | { tee -a "$STATE_DIR/logs/errors.log" >&2 || true; }
		failed=1
	fi
}

if [ "$#" -gt 0 ]; then
	for d in "$@"; do
		d="$(cd "$d" 2>/dev/null && pwd -P)" || continue
		case "$d" in "$(cd "$main-wt" && pwd -P)"/bot-*) clean_one "$d" ;; *) echo "skipping $d: not a bot-* worktree" >&2 ;; esac
	done
else
	for d in "${main}"-wt/bot-*; do
		[ -d "$d" ] || continue
		d="$(cd "$d" 2>/dev/null && pwd -P)" || continue   # another run just removed it
		case "$here/" in "$d"/*) continue ;; esac
		[ -n "$(find "$d" -maxdepth 0 -mmin "+$((hours * 60))")" ] || continue
		clean_one "$d"
	done
fi
git -C "$main" worktree prune 2>/dev/null || true
[ "$failed" -eq 0 ] || exit 1
