#!/usr/bin/env bash
# Tests how setup-github.sh finds the digest issue (#126) and that a second run makes no second board (#268), with a fake gh, on a copy of factory/ in a temp repo. (`factory digest`
# is tested in test_digest.py; the digest_issue helper in lib.sh goes when setup-github.sh is ported.)
# Run when digest_issue or the digest part of setup-github.sh changes: bash factory/tests/digest-test.sh
set -uo pipefail
src="$(cd "$(dirname "$0")/.." && pwd -P)"
tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT
git init -q "$tmp/repo" && cp -R "$src" "$tmp/repo/factory" && rm -f "$tmp/repo/factory/project.env"
bin="$tmp/repo/factory/bin"; env="$tmp/repo/factory/project.env"
export ISSUES="$tmp/issues" CREATED="$tmp/created" BOARDS="$tmp/boards"   # ISSUES: one line per issue "<number> <open|closed> [digest]"
# A main branch without the factory, as before an install is committed: the settings are the checkout's own.
git -C "$tmp/repo" update-ref refs/remotes/origin/main "$(git -C "$tmp/repo" -c user.name=t -c user.email=t@t commit-tree -m base "$(git -C "$tmp/repo" mktree </dev/null)")"
export FACTORY_HOME="$tmp/home"
printf '%s\n' FACTORY_REPO=acme/app FACTORY_OWNER=acme FACTORY_BASE=main FACTORY_MAIN_CHECKOUT="$tmp/repo" \
	FACTORY_PROJECT_ID=P FACTORY_PROJECT_NUMBER=1 >>"$tmp/repo/factory/config.sh"
fails=0
check() { if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "FAIL $1: expected '$2', got '$3'"; fails=$((fails+1)); fi; }
# Fake gh. LAG=1: a label lookup sees no issue yet (index lag right after creation). GH_FAIL_API=1: `gh api` fails.
gh() { [ -z "${GH_FAIL_API:-}" ] || [ "$1" != api ] || { echo "HTTP 401: Bad credentials" >&2; return 1; }
	local q="" a; for a in "$@"; do [ "${prev:-}" = --jq ] && q="$a"; prev="$a"; done; prev=""
	case "$1 ${2:-}" in
	"api repos/acme/app/issues?"*)
		if [ -n "${LAG:-}" ]; then echo '[]'; else awk '$2=="open" && $3=="digest" {print $1}' "$ISSUES" | jq -R '{number:tonumber}' | jq -s .; fi | jq -r "$q" ;;
	"api repos/acme/app/issues/"*)
		local n="${2##*/}" st; st="$(awk -v n="$n" '$1==n {print $2}' "$ISSUES")"
		[ -n "$st" ] || { echo "HTTP 404: Not Found" >&2; return 1; }
		jq -n --arg s "$st" '{state:$s}' | jq -r "$q" ;;
	"issue create")
		local n=$(( $(wc -l <"$ISSUES") + 100 )); echo "$n open digest" >>"$ISSUES"; echo "$n" >>"$CREATED"
		echo "https://github.com/acme/app/issues/$n" ;;
	"project field-list") echo '{"fields":[]}' ;;
	"project field-create") [ -z "${GH_FAIL_FIELD:-}" ] || return 1 ;;
	"project create") echo x >>"$BOARDS"; echo '{"number":7,"id":"P7"}' ;;
	*) : ;;   # label create, issue pin
	esac; }
export -f gh
reset() { : >"$ISSUES"; : >"$CREATED"; rm -f "$env"; }
lines() { wc -l <"$1" | tr -d ' '; }
saved() { sed -n 's/^FACTORY_DIGEST_ISSUE=//p' "$env"; }

# QA K3 (#152): run setup twice while the label lookup lags: the second run reuses the saved number, no second issue.
reset
LAG=1 "$bin/setup-github.sh" >/dev/null 2>&1; check "K3 run 1 exits 0" 0 "$?"
first="$(saved)"; check "K3 run 1 creates 1 issue" 1 "$(lines "$CREATED")"
LAG=1 "$bin/setup-github.sh" >/dev/null 2>&1; check "K3 run 2 exits 0" 0 "$?"
check "K3 run 2 creates no more" 1 "$(lines "$CREATED")"; check "K3 run 2 keeps the saved number" "$first" "$(saved)"

# K3: no project.env yet but an issue labeled factory:digest exists: use it, create nothing.
reset; echo "151 open digest" >"$ISSUES"
"$bin/setup-github.sh" >/dev/null 2>&1; check "K3 no env: exits 0" 0 "$?"
check "K3 no env: creates nothing" 0 "$(lines "$CREATED")"; check "K3 no env: saves #151" 151 "$(saved)"

# The saved number points at a closed issue: drop it, use the open labeled issue (review suggestion).
reset; printf '%s\n' "90 closed digest" "151 open digest" >"$ISSUES"; echo "FACTORY_DIGEST_ISSUE=90" >"$env"
"$bin/setup-github.sh" >/dev/null 2>&1; check "closed issue: setup saves #151" 151 "$(saved)"
check "closed issue: setup creates nothing" 0 "$(lines "$CREATED")"

# gh fails (signed out): setup creates no duplicate issue.
reset; echo "FACTORY_DIGEST_ISSUE=151" >"$env"
GH_FAIL_API=1 "$bin/setup-github.sh" >/dev/null 2>&1; rc=$?; check "gh fails: setup exits non-zero" yes "$([ "$rc" -ne 0 ] && echo yes || echo no)"
check "gh fails: setup creates nothing" 0 "$(lines "$CREATED")"

# A new project (#268): the board's ids go to .factory/project.env in the checkout, and a second run before the merge finds them
# there, also with the CRs of core.autocrlf.
reset; : >"$BOARDS"; mkdir -p "$tmp/repo/.factory" "$FACTORY_HOME/projects/app"; rm "$tmp/repo/factory/config.sh"
{ cygpath -m "$tmp/repo" 2>/dev/null || echo "$tmp/repo"; } >"$FACTORY_HOME/projects/app/path"
printf '%s\n' FACTORY_REPO=acme/app FACTORY_OWNER=acme FACTORY_BASE=main >"$FACTORY_HOME/projects/app/config.sh"
new="$tmp/repo/.factory/project.env"
# The program is on the main branch, the pull request with .factory/ is not merged: the settings do not know the board yet.
git -C "$tmp/repo" add factory/defaults
git -C "$tmp/repo" update-ref refs/remotes/origin/main "$(git -C "$tmp/repo" -c user.name=t -c user.email=t@t commit-tree -m program "$(git -C "$tmp/repo" write-tree)")"
GH_FAIL_FIELD=1 "$bin/setup-github.sh" >/dev/null 2>&1; rc=$?; check "new project: a run that stops after the board exits non-zero" yes "$([ "$rc" -ne 0 ] && echo yes || echo no)"
"$bin/setup-github.sh" >/dev/null 2>&1; check "new project: run 1 exits 0" 0 "$?"
sed -i.bak 's/$/\r/' "$new"; rm "$new.bak"
"$bin/setup-github.sh" >/dev/null 2>&1; check "new project: run 2 exits 0" 0 "$?"
check "new project: one board" 1 "$(lines "$BOARDS")"; check "new project: one digest issue" 1 "$(lines "$CREATED")"
check "new project: the ids are in .factory/" "FACTORY_PROJECT_ID=P7" "$(grep '^FACTORY_PROJECT_ID=' "$new")"
check "new project: nothing in factory/" no "$([ -e "$env" ] && echo yes || echo no)"

[ "$fails" -eq 0 ] || { echo "digest-test: $fails failed"; exit 1; }
echo "digest-test: all passed"
