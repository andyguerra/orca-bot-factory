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
wts="$(cd "$tmp" && pwd -P)/repo-wt"; place="$wts/factory-release"
there() { if [ -e "$1" ]; then echo yes; else echo no; fi; }
forget_release() { echo none >"$state/last-release"; rm -f "$tmp/installed"; }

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
for d in .targets/release bot-builder-opus-1; do mkdir -p "$wts/$d"; echo mine >"$wts/$d/x"; done
out="$("$repo/factory/bin/release.sh" 2>&1)"; check "K3 exits 0" 0 "$?"
check "K3 reports" "RELEASE=installed SHA=$sha" "$(tail -n1 <<<"$out")"
check "K3 the command ran in the release worktree with the commit" "$place $sha" "$(cat "$tmp/installed")"
case "/$(cat "$tmp/installed")/" in */.git/*) ok=no ;; *) ok=yes ;; esac; check "K3 its path has no .git part" yes "$ok"
check "K3 records the release" "$sha" "$(cat "$state/last-release")"
check "K3 logs installed" installed "$(jq -r --arg s "$sha" 'select(.station=="release" and .ref==$s)|.result' "$runs")"
check "K3 removes the worktree" no "$(there "$place")"
check "K3 leaves everything else beside the checkout" "mine mine" "$(cat "$wts/.targets/release/x" "$wts/bot-builder-opus-1/x" | xargs)"

# K4: a failed release left its folder, in the place used now and in the one used before #364 → the next run removes both.
forget_release
git -C "$repo" worktree add -q --detach "$place" "$sha"; echo left >"$place/left"
git -C "$repo" worktree add -q --detach "$state/release-wt" "$sha"
out="$("$repo/factory/bin/release.sh" 2>&1)"; check "K4 exits 0" 0 "$?"
check "K4 releases" "RELEASE=installed SHA=$sha" "$(tail -n1 <<<"$out")"
check "K4 removes both leftovers" "no no" "$(there "$place") $(there "$state/release-wt")"
forget_release
git -C "$repo" worktree add -q --detach "$place" "$sha"; git -C "$repo" worktree lock "$place" # as a run killed in `worktree add` leaves it
out="$("$repo/factory/bin/release.sh" 2>&1)"; check "K4 a locked leftover does not stop it" 0 "$?"

# K5: the place holds something that is not a worktree of this repo → it stays, the run says why, nothing is released.
stopped() { # case, what the output must say
	forget_release
	out="$("$repo/factory/bin/release.sh" 2>&1)"; check "$1 exits 1" 1 "$?"
	case "$out" in *"$2"*) ok=yes ;; *) ok=no ;; esac; check "$1 says why" yes "$ok"
	check "$1 last-release unchanged" none "$(cat "$state/last-release")"
	check "$1 logs fail, which wakes the Medic" "fail no folder to run in" "$(tail -n1 "$runs" | jq -r '.result+" "+.note')"
	check "$1 the release command did not run" no "$(there "$tmp/installed")"
}
mkdir "$place"; echo mine >"$place/x"
stopped "K5 a plain folder" "factory-release is not a worktree of this repository"
check "K5 a plain folder is still there" mine "$(cat "$place/x")"
rm -r "$place"; git clone -q "$tmp/origin.git" "$place"; echo mine >"$place/x"
stopped "K5 another clone" "factory-release is not a worktree of this repository"
check "K5 another clone is still there" mine "$(cat "$place/x")"
rm -rf "$place"

# K6: the folder beside the checkout cannot be made → the run says why, nothing is released.
mv "$wts" "$tmp/wts.keep"; echo mine >"$wts"
stopped "K6" "could not make "
rm "$wts"; mv "$tmp/wts.keep" "$wts"

# K7: started from a worktree of the repo → the same place.
forget_release
git -C "$repo" worktree add -q --detach "$tmp/linked" "$sha"; cp -R "$repo/factory" "$tmp/linked/factory"
"$tmp/linked/factory/bin/release.sh" >/dev/null 2>&1; check "K7 exits 0" 0 "$?"
check "K7 the command ran in the same place" "$place $sha" "$(cat "$tmp/installed")"

# K8: a second clone whose config names the first as FACTORY_MAIN_CHECKOUT → its own place (made with its parent), the first's is untouched.
forget_release
git clone -q "$tmp/origin.git" "$tmp/second"; cp -R "$repo/factory" "$tmp/second/factory"
git -C "$repo" worktree add -q --detach "$place" "$sha"; echo first >"$place/x"
"$tmp/second/factory/bin/release.sh" >/dev/null 2>&1; check "K8 exits 0" 0 "$?"
check "K8 the command ran beside the second clone" "$(cd "$tmp" && pwd -P)/second-wt/factory-release $sha" "$(cat "$tmp/installed")"
check "K8 the first clone's folder is untouched" first "$(cat "$place/x")"

[ "$fails" -eq 0 ] || { echo "$fails failed"; exit 1; }
echo "PASS"
