#!/usr/bin/env bash
# Tests release.sh: it releases origin/<base> once per commit, and only after verify.sh passes in a clean worktree.
# Run when it changes: bash factory/tests/release-test.sh
set -uo pipefail
src="$(cd "$(dirname "$0")/.." && pwd -P)"
tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT
gh() { :; }; export -f gh
export FACTORY_HOME="$tmp/home"
fails=0
check() { if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "FAIL $1: expected '$2', got '$3'"; fails=$((fails+1)); fi; }

# origin with one commit on main whose verify.sh fails; the repo is a clone of it with the factory installed.
git init -q --bare -b main "$tmp/origin.git"
git clone -q "$tmp/origin.git" "$tmp/repo" 2>/dev/null; repo="$tmp/repo"
mkdir -p "$repo/tools/dev"
printf '#!/usr/bin/env bash\necho "verify: failed on purpose"; exit 1\n' >"$repo/tools/dev/verify.sh"; chmod +x "$repo/tools/dev/verify.sh"
git -C "$repo" add -A && git -C "$repo" -c user.name=t -c user.email=t@t commit -qm one && git -C "$repo" push -q origin HEAD:main
cp -R "$src" "$repo/factory" && rm -f "$repo/factory/project.env"
printf 'FACTORY_REPO="acme/app"\nFACTORY_OWNER="acme"\nFACTORY_BASE="main"\nFACTORY_MAIN_CHECKOUT="%s"\n' "$repo" >>"$repo/factory/config.sh"
# The project's release command records where it ran and which commit it got.
# shellcheck disable=SC2016 # the release command expands $(pwd -P) and $FACTORY_RELEASE_SHA when it runs, not here
printf 'FACTORY_RELEASE='"'"'echo "$(pwd -P) $FACTORY_RELEASE_SHA" >"%s/installed"'"'"'\n' "$tmp" >>"$repo/factory/config.sh"
state="$(git -C "$repo" rev-parse --path-format=absolute --git-common-dir)/factory"
runs="$state/runs.jsonl"
sha="$(git -C "$repo" rev-parse HEAD)"

# K0: no release command in config.sh → skip before any git work.
cp "$repo/factory/config.sh" "$tmp/config.keep"; echo 'FACTORY_RELEASE=""' >>"$repo/factory/config.sh"
out="$("$repo/factory/bin/release.sh" 2>&1)"; check "K0 exits 0" 0 "$?"
check "K0 skips and says why" "RELEASE=skip (FACTORY_RELEASE is empty: the project sets it in .factory/config.sh)" "$out"
cp "$tmp/config.keep" "$repo/factory/config.sh"

# K1: this commit was already released → skip, change nothing.
mkdir -p "$state"; echo "$sha" >"$state/last-release"
out="$("$repo/factory/bin/release.sh" 2>&1)"; check "K1 exits 0" 0 "$?"
check "K1 skips" "RELEASE=skip (nothing new)" "$(tail -n1 <<<"$out")"
check "K1 logs nothing" 0 "$(cat "$runs" 2>/dev/null | wc -l | tr -d ' ')"

# K2: a new commit whose verify.sh fails → exit 1, a `fail` line for the commit, last-release unchanged.
echo 0000000000000000000000000000000000000000 >"$state/last-release"
out="$("$repo/factory/bin/release.sh" 2>&1)"; check "K2 exits 1" 1 "$?"
case "$out" in *"RELEASE=fail LOG="*"verify: failed on purpose"*) ok=yes ;; *) ok=no ;; esac; check "K2 reports the failure with the log tail" yes "$ok"
check "K2 logs fail for the commit" "fail" "$(jq -r --arg s "$sha" 'select(.station=="release" and .ref==$s)|.result' "$runs")"
check "K2 last-release unchanged" 0000000000000000000000000000000000000000 "$(cat "$state/last-release")"
check "K2 the release command did not run" no "$([ -f "$tmp/installed" ] && echo yes || echo no)"

# K3: verify.sh passes → the command runs in a worktree at the commit, which is recorded, logged and cleaned up.
printf '#!/usr/bin/env bash\nexit 0\n' >"$repo/tools/dev/verify.sh"
git -C "$repo" -c user.name=t -c user.email=t@t commit -qam two && git -C "$repo" push -q origin HEAD:main
sha="$(git -C "$repo" rev-parse HEAD)"
out="$("$repo/factory/bin/release.sh" 2>&1)"; check "K3 exits 0" 0 "$?"
check "K3 reports" "RELEASE=installed SHA=$sha" "$(tail -n1 <<<"$out")"
check "K3 the command ran in the release worktree with the commit" "$(cd "$state" && pwd -P)/release-wt $sha" "$(cat "$tmp/installed")"
check "K3 records the release" "$sha" "$(cat "$state/last-release")"
check "K3 logs installed" installed "$(jq -r --arg s "$sha" 'select(.station=="release" and .ref==$s)|.result' "$runs")"
check "K3 removes the worktree" no "$([ -d "$state/release-wt" ] && echo yes || echo no)"

[ "$fails" -eq 0 ] || { echo "$fails failed"; exit 1; }
echo "PASS"
