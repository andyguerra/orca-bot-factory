#!/usr/bin/env bash
# Releases origin/<base> once per commit. In a clean worktree at that commit, verify.sh must pass, then the project's
# release command (FACTORY_RELEASE in config.sh) runs there to build and install the app. When either fails, nothing
# is recorded as released and the next run tries the same commit again. The command gets the commit as FACTORY_RELEASE_SHA.
. "$(dirname "$0")/lib.sh"
[ -n "${FACTORY_RELEASE:-}" ] || { echo "RELEASE=skip (FACTORY_RELEASE is empty: the project sets it in .factory/config.sh)"; exit 0; }
git -C "$REPO_ROOT" fetch -q origin
sha="$(git -C "$REPO_ROOT" rev-parse "origin/$FACTORY_BASE")"
last="$(cat "$STATE_DIR/last-release" 2>/dev/null || true)"
[ "$sha" != "$last" ] || { echo "RELEASE=skip (nothing new)"; exit 0; }
wt="$STATE_DIR/release-wt"
log="$STATE_DIR/logs/release-${sha:0:12}.log"
git -C "$REPO_ROOT" worktree remove --force "$wt" 2>/dev/null || true
git -C "$REPO_ROOT" worktree add -q --detach "$wt" "$sha"
if ! (cd "$wt" && ./tools/dev/verify.sh && FACTORY_RELEASE_SHA="$sha" bash -c "$FACTORY_RELEASE") >"$log" 2>&1; then
	log_run release "$sha" fail; echo "RELEASE=fail LOG=$log"; tail -30 "$log"; exit 1
fi
git -C "$REPO_ROOT" worktree remove --force "$wt" || true
echo "$sha" > "$STATE_DIR/last-release"
log_run release "$sha" installed
echo "RELEASE=installed SHA=$sha"
