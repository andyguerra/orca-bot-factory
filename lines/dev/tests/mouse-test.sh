#!/usr/bin/env bash
# Tests the QA picker (next-pr.sh) and the mouse lock (mouse.sh) with a fake gh, on a copy of factory/ in a temp repo.
# Run when either changes: bash factory/tests/mouse-test.sh
set -uo pipefail
src="$(cd "$(dirname "$0")/.." && pwd -P)"
tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT
git init -q "$tmp/repo" && cp -R "$src" "$tmp/repo/factory"
bin="$tmp/repo/factory/bin"
export FIX="$tmp/prs.json"
fails=0
check() { # name expected actual
	if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "FAIL $1: expected '$2', got '$3'"; fails=$((fails+1)); fi
}

# Fake gh: reads and edits $FIX (array {number,state,labels:[{name}]}). GH_FAIL=read|delete fakes an API error;
# GH_RACE=<pr> fakes the label being withdrawn right after the read (before DELETE). DELETE of a missing label fails like a real 404.
gh() {
	local q="" n="" label="" sub="$1 ${2:-}" a
	for a in "$@"; do [ "${prev:-}" = --jq ] && q="$a"; [ "${prev:-}" = --label ] && label="$a"; prev="$a"; done
	case "$sub" in
	"pr list")
		jq --arg l "$label" '[.[]|select(.state=="OPEN" and any(.labels[];.name==$l))]' "$FIX" | jq -r "$q" ;;
	"pr view")
		[ "${GH_FAIL:-}" != read ] || return 1
		jq --argjson n "$3" '.[]|select(.number==$n)' "$FIX" | jq -r "$q"
		if [ "${GH_RACE:-}" = "$3" ]; then
			jq --argjson n "$3" 'map(if .number==$n then .labels|=map(select(.name!="qa:mouse-ok")) else . end)' "$FIX" >"$FIX.t" && mv "$FIX.t" "$FIX"
		fi ;;
	"api -X")
		[ "$3" = DELETE ] || return 0
		[ "${GH_FAIL:-}" != delete ] || return 1
		n="$(cut -d/ -f5 <<<"$4")"; a="${4##*/}"; a="${a//%3A/:}"
		jq -e --argjson n "$n" --arg l "$a" 'any(.[]|select(.number==$n)|.labels[]; .name==$l)' "$FIX" >/dev/null || return 1
		jq --argjson n "$n" --arg l "$a" 'map(if .number==$n then .labels|=map(select(.name!=$l)) else . end)' "$FIX" >"$FIX.t" && mv "$FIX.t" "$FIX" ;;
	"api repos/"*)
		[ "${GH_FAIL:-}" != read ] || return 1
		n="$(cut -d/ -f5 <<<"$2")"
		jq -r --argjson n "$n" '.[]|select(.number==$n)|.labels[].name' "$FIX" ;;
	*) echo "fake gh: unknown '$*'" >&2; return 1 ;;
	esac
}
export -f gh

pr() { # number label...
	local n="$1"; shift
	jq -cn --argjson n "$n" '$ARGS.positional|{number:$n,state:"OPEN",labels:map({name:.})}' --args "$@"
}
fixture() { jq -s . >"$FIX"; }

# 1. Picker: qa:mouse-ok only matters at factory:qa, or needs-human with QA's qa:needs-mouse mark.
{ pr 1 factory:review qa:mouse-ok; pr 2 factory:rework qa:mouse-ok; pr 4 factory:needs-human qa:mouse-ok
  pr 6 factory:qa size:S; } | fixture
check "other review/rework/needs-human do not jump ahead, falls back to factory:qa" 6 "$("$bin/next-pr.sh" qa)"
{ pr 1 factory:review qa:mouse-ok; pr 5 factory:needs-human qa:needs-mouse qa:mouse-ok; pr 6 factory:qa size:S; } | fixture
check "needs-human waiting for the mouse goes first" 5 "$("$bin/next-pr.sh" qa)"
check "size filter still applies (S)" 6 "$("$bin/next-pr.sh" qa S)"
check "size filter still applies (M)" 5 "$("$bin/next-pr.sh" qa M)"
check "the Reviewer ignores the mouse label" 1 "$("$bin/next-pr.sh" review)"
{ pr 1 factory:review qa:mouse-ok; } | fixture
"$bin/next-pr.sh" qa >/dev/null 2>&1; check "no QA PR means exit 1" 1 "$?"

# 2. The mouse lock.
{ pr 1 factory:review qa:mouse-ok; pr 5 factory:needs-human qa:needs-mouse qa:mouse-ok; } | fixture
"$bin/mouse.sh" claim 1 >/dev/null 2>&1; check "a PR still in review cannot borrow the mouse" 1 "$?"
check "...and the label stays" true "$(jq '.[]|select(.number==1)|any(.labels[];.name=="qa:mouse-ok")' "$FIX")"
for i in 1 2 3 4; do ( "$bin/mouse.sh" claim 5 >/dev/null 2>&1; echo "$?" >"$tmp/claim.$i" ) & done; wait
check "four overlapping QA runs: exactly one gets the mouse" 1 "$(cat "$tmp"/claim.* | grep -cx 0)"
check "the approval label is removed" false "$(jq '.[]|select(.number==5)|any(.labels[];.name=="qa:mouse-ok")' "$FIX")"
"$bin/mouse.sh" release 1 >/dev/null 2>&1; check "another PR cannot release the lock" 1 "$?"
"$bin/mouse.sh" release 5; check "release the lock" 0 "$?"
"$bin/mouse.sh" claim 5 >/dev/null 2>&1; check "an approval is used once" 1 "$?"

# 3. The mouse only after GitHub confirms the label removal; every failure releases the lock.
lock="$tmp/repo/.git/factory/mouse.lock"
held() { [ -d "$lock" ] && echo yes || echo no; }
for mode in read delete; do
	{ pr 7 factory:qa qa:mouse-ok; } | fixture
	GH_FAIL=$mode "$bin/mouse.sh" claim 7 >/dev/null 2>&1; check "$mode error while removing the label: claim fails" 1 "$?"
	check "...and releases the lock" no "$(held)"
done
check "...the approval label stays for a later run" true "$(jq '.[]|select(.number==7)|any(.labels[];.name=="qa:mouse-ok")' "$FIX")"
GH_RACE=7 "$bin/mouse.sh" claim 7 >/dev/null 2>&1; check "label withdrawn mid-claim: claim fails" 1 "$?"
check "...and releases the lock" no "$(held)"
( GH_FAIL=read; . "$bin/lib.sh"; label_rm 7 qa:mouse-ok ) >/dev/null 2>&1 || r=$?; check "label_rm fails when the label read fails" 1 "${r:-0}"

# 4. The lock never expires by itself: a long QA run keeps the mouse, the next run waits.
{ pr 7 factory:qa qa:mouse-ok; pr 8 factory:qa qa:mouse-ok; } | fixture
"$bin/mouse.sh" claim 7 >/dev/null; check "the first run gets the mouse for PR 7" yes "$(held)"
touch -t 202001010000 "$lock"
"$bin/mouse.sh" claim 8 >/dev/null 2>&1; check "the running run's old lock still blocks the PR 8 run" 1 "$?"
check "...PR 8 keeps its approval label" true "$(jq '.[]|select(.number==8)|any(.labels[];.name=="qa:mouse-ok")' "$FIX")"
check "status says who holds it" "held: pr#7" "$("$bin/mouse.sh" status | cut -d' ' -f1-2)"
"$bin/mouse.sh" release pr#7; check "release by hand as suggested (pr#7)" no "$(held)"
"$bin/mouse.sh" claim 8 >/dev/null; check "once the earlier run ends PR 8 gets it" 0 "$?"
"$bin/mouse.sh" release 8

[ "$fails" -eq 0 ] && echo "PASS" || { echo "$fails failed"; exit 1; }
