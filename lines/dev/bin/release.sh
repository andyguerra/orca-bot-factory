#!/usr/bin/env bash
# Releases under the "single installed build" policy of AGENTS.md:
# build from origin/main in staging, qualify with verify.sh, and only then replace /Applications/Puff.app.
. "$(dirname "$0")/lib.sh"
git -C "$REPO_ROOT" fetch -q origin
sha="$(git -C "$REPO_ROOT" rev-parse "origin/$FACTORY_BASE")"
last="$(cat "$STATE_DIR/last-release" 2>/dev/null || true)"
[ "$sha" != "$last" ] || { echo "RELEASE=skip (nothing new)"; exit 0; }
wt="$STATE_DIR/release-wt"; staging="$(mktemp -d "${TMPDIR:-/tmp}/puff-staging.XXXXXX")"
log="$STATE_DIR/logs/release-${sha:0:12}.log"
git -C "$REPO_ROOT" worktree remove --force "$wt" 2>/dev/null || true
git -C "$REPO_ROOT" worktree add -q --detach "$wt" "$sha"
if ! { (cd "$wt" && ./tools/dev/verify.sh && ./tools/dev/export-macos.sh "$staging/Puff.app" \
	&& { [ -f "$staging/Puff.app/Contents/Frameworks/libTobiNativeUI.dylib" ] \
		|| { echo "release: the export lacks libTobiNativeUI.dylib (SwiftUI Settings), not installing"; false; }; }); } >"$log" 2>&1; then
	log_run release "$sha" fail; rm -rf "$staging"; echo "RELEASE=fail LOG=$log"; tail -30 "$log"; exit 1
fi
osascript -e 'quit app "Puff"' >/dev/null 2>&1 || true; sleep 2
rm -rf /Applications/Puff.app && ditto "$staging/Puff.app" /Applications/Puff.app
rm -rf "$staging"; git -C "$REPO_ROOT" worktree remove --force "$wt" || true
echo "$sha" > "$STATE_DIR/last-release"
open -a /Applications/Puff.app || true
log_run release "$sha" installed
echo "RELEASE=installed SHA=$sha"
