#!/usr/bin/env bash
# Tests claim.sh (WIP under a lock) with a fake gh, on a copy of factory/ in a temp repo.
# Run when claim.sh changes: bash factory/tests/claim-test.sh
set -uo pipefail
src="$(cd "$(dirname "$0")/.." && pwd -P)"
tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT
git init -q "$tmp/repo" && cp -R "$src" "$tmp/repo/factory"
bin="$tmp/repo/factory/bin"
state="$tmp/repo/.git/factory"
export FIX="$tmp/issues.json"
fails=0
check() { # name expected actual
	if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "FAIL $1: expected '$2', got '$3'"; fails=$((fails+1)); fi
}

# Fake gh: $FIX is an array {number,title,labels:[name]}. GH_SLEEP=<seconds> stretches the list read so parallel runs can cut in.
gh() {
	local q="" want=() a prev="" sub="$1 ${2:-}" n
	for a in "$@"; do
		[ "$prev" = --jq ] && q="$a"; [ "$prev" = --label ] && want+=("$a"); prev="$a"
	done
	case "$sub" in
	"pr list") echo "" ;;
	"issue list")
		sleep "${GH_SLEEP:-0}"
		jq -c '[.[]|select(.labels as $l|all($ARGS.positional[];. as $w|$l|index($w)))]' --args "${want[@]}" <"$FIX" | jq -r "$q" ;;
	"issue view") case "$*" in
		*"--json state"*) [ "$3" != "${GH_FAIL_STATE:-}" ] || { echo "HTTP 503" >&2; return 1; }; echo OPEN ;;
		*"--json body"*) jq -r --argjson n "$3" '.[]|select(.number==$n)|.body // ""' "$FIX" ;;
		*) jq -r --argjson n "$3" '.[]|select(.number==$n)|.title' "$FIX" ;;
		esac ;;
	"issue edit"|"issue comment") ;;
	"api repos/"*"/issues?"*) # issue list over REST: filter by the query's labels=a,b
		sleep "${GH_SLEEP:-0}"
		a="${2#*labels=}"; IFS=, read -ra want <<<"${a%%&*}"
		jq -c '[.[]|select(.labels as $l|all($ARGS.positional[];. as $w|$l|index($w)))]' --args "${want[@]}" <"$FIX" | jq -r "$q" ;;
	"api -X")
		n="$(cut -d/ -f5 <<<"$4")"
		if [ "$3" = POST ]; then
			for a in "${@:5}"; do case "$a" in labels*) jq --argjson n "$n" --arg l "${a#labels[]=}" 'map(if .number==$n then .labels+=[$l] else . end)' "$FIX" >"$FIX.t.$$" && mv "$FIX.t.$$" "$FIX" ;; esac; done
		else
			a="${4##*/}"; a="${a//%3A/:}"
			jq --argjson n "$n" --arg l "$a" 'map(if .number==$n then .labels-=[$l] else . end)' "$FIX" >"$FIX.t.$$" && mv "$FIX.t.$$" "$FIX"
		fi ;;
	"api repos/"*) n="$(cut -d/ -f5 <<<"$2")"; jq -r --argjson n "$n" '.[]|select(.number==$n)|.labels[]' "$FIX" ;;
	*) echo "fake gh: unknown '$*'" >&2; return 1 ;;
	esac
}
export -f gh
issue() { local n="$1"; shift; jq -cn --argjson n "$n" '$ARGS.positional|{number:$n,title:"Task \($n)",labels:.}' --args "$@"; }
fixture() { jq -s . >"$FIX"; }
labels_of() { jq -r --argjson n "$1" '.[]|select(.number==$n)|.labels|sort|join(",")' "$FIX"; }
count_building() { jq '[.[]|select(.labels|index("factory:building"))]|length' "$FIX"; }

# K1: room left → take the lowest ready issue.
{ issue 5 factory:ready builder:sonnet; issue 3 factory:ready builder:sonnet; } | fixture
out="$("$bin/claim.sh" sonnet 2>/dev/null)"; rc=$?
check "K1 exit 0" 0 "$rc"
check "K1 takes the lowest issue" 3 "$(sed -n 's/^ISSUE=//p' <<<"$out")"
check "K1 moves to building" "builder:sonnet,factory:building" "$(labels_of 3)"
lockf -t 0 "$state/claim-sonnet.lock" true; check "K1 releases the lock on exit" 0 "$?"

# K2: full → take nothing, log wip-full, the ready issue stays.
{ issue 1 factory:building builder:sonnet; issue 5 factory:ready builder:sonnet; } | fixture
: > "$state/runs.jsonl"
"$bin/claim.sh" sonnet >/dev/null 2>&1; rc=$?
check "K2 non-zero exit" 1 "$rc"
check "K2 ready issue keeps its labels" "builder:sonnet,factory:ready" "$(labels_of 5)"
check "K2 ghi wip-full" 1 "$(grep -c '"result":"wip-full"' "$state/runs.jsonl")"
{ issue 1 factory:building builder:opus; issue 5 factory:ready builder:sonnet; } | fixture
"$bin/claim.sh" sonnet >/dev/null 2>&1; check "K2 building in another lane does not count" 0 "$?"

# K3: two runs at once, exactly 1 slot left → only one run takes it.
{ issue 5 factory:ready builder:sonnet; issue 6 factory:ready builder:sonnet; } | fixture
GH_SLEEP=1 "$bin/claim.sh" sonnet >"$tmp/a.out" 2>/dev/null & pa=$!
GH_SLEEP=1 "$bin/claim.sh" sonnet >"$tmp/b.out" 2>/dev/null & pb=$!
wait $pa; ra=$?; wait $pb; rb=$?
check "K3 exactly one run succeeds" 1 "$(( (ra==0) + (rb==0) ))"
check "K3 only one issue building" 1 "$(count_building)"

# K4: a lock file left by a dead run (nobody holds it) → no block, the next run still takes work.
{ issue 5 factory:ready builder:sonnet; } | fixture
touch -t 202001010000 "$state/claim-sonnet.lock"
out="$("$bin/claim.sh" sonnet 2>/dev/null)"; rc=$?
check "K4 takes work despite the old lock" 0 "$rc"
check "K4 takes issue 5" 5 "$(sed -n 's/^ISSUE=//p' <<<"$out")"

# K5: abandoned lock + 8 parallel runs, exactly 1 slot left → every round only one run takes it.
bad=0
for r in $(seq 10); do
	{ issue 5 factory:ready builder:sonnet; issue 6 factory:ready builder:sonnet; } | fixture
	touch -t 202001010000 "$state/claim-sonnet.lock"
	pids=(); for i in $(seq 8); do GH_SLEEP=0.3 "$bin/claim.sh" sonnet >/dev/null 2>&1 & pids+=($!); done
	ok=0; for p in "${pids[@]}"; do wait "$p" && ok=$((ok+1)); done
	[ "$ok" -eq 1 ] && [ "$(count_building)" -eq 1 ] || bad=$((bad+1))
done
check "K5 old lock + 8 runs: rounds with ≠1 taker" 0 "$bad"

# K6: a dependency state cannot be read (503) → take nothing, the issue stays ready, both precheck and claim report it.
{ issue 5 factory:ready builder:sonnet | jq -c '.body="**Depends on: #11 (merge first).**"'; } | fixture
: > "$state/runs.jsonl"
GH_FAIL_STATE=11 "$bin/has-work.sh" sonnet >/dev/null 2>"$tmp/hw.err"; rc=$?
check "K6 precheck opens no run" 1 "$rc"
check "K6 precheck reports the lookup error" 1 "$(grep -c 'could not read the state of #11' "$tmp/hw.err")"
out="$(GH_FAIL_STATE=11 "$bin/claim.sh" sonnet 2>"$tmp/cl.err")"; rc=$?
check "K6 claim non-zero exit" 1 "$rc"
check "K6 claim prints no ISSUE" "" "$(sed -n 's/^ISSUE=//p' <<<"$out")"
check "K6 claim reports unverified" 1 "$(grep -c 'could not verify the dependencies of #5' "$tmp/cl.err")"
check "K6 issue stays ready" "builder:sonnet,factory:ready" "$(labels_of 5)"
check "K6 ghi deps-error" 1 "$(grep -c '"result":"deps-error"' "$state/runs.jsonl")"
# K6b: a later issue without errors is still taken.
{ issue 5 factory:ready builder:sonnet | jq -c '.body="**Depends on: #11 (merge first).**"'; issue 6 factory:ready builder:sonnet; } | fixture
out="$(GH_FAIL_STATE=11 "$bin/claim.sh" sonnet 2>/dev/null)"
check "K6b skips #5, takes #6" 6 "$(sed -n 's/^ISSUE=//p' <<<"$out")"

[ "$fails" -eq 0 ] && echo "all passed" || { echo "$fails failed"; exit 1; }
