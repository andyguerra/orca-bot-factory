#!/usr/bin/env bash
# Tests that log_run writes the bot run log standard, version 1 (factory/spec/bot-run-log-v1.schema.json):
# every line has the required fields and only the schema's words, and each station/result gets the same
# role, outcome and place that Bot Metrics works out for older lines (its src/runlog.test.ts uses this table too).
# Run when lib.sh's log_run or run_words changes: bash factory/tests/runlog-test.sh
set -uo pipefail
src="$(cd "$(dirname "$0")/.." && pwd -P)"
schema="$src/spec/bot-run-log-v1.schema.json"
tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT
git init -q "$tmp/repo" && cp -R "$src" "$tmp/repo/factory"
runs="$tmp/repo/.git/factory/runs.jsonl"; mkdir -p "${runs%/*}"
fails=0
check() { # name expected actual
	if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "FAIL $1: expected '$2', got '$3'"; fails=$((fails+1)); fi
}
log() { (cd "$tmp/repo" && gh() { :; } && export -f gh && . factory/bin/lib.sh && log_run "$@"); }

# station | result | ref | role outcome place ("-" = no place)
while IFS='|' read -r st res ref want; do
	[ -n "$st" ] || continue
	: > "$runs"; log "$st" "$ref" "$res" 2 "a note"
	got="$(jq -r '[.role, .outcome, (.place // "-")]|join(" ")' "$runs")"
	check "$st $res $ref → $want" "$want" "$got"
done <<'EOF'
stage|ready|issue#1|board moved ready
stage|needs-human|issue#1|board needs-human human
builder-opus|claimed-rework|pr#1|build claimed build
builder-sonnet|opened|pr#1|build opened review
builder-sonnet|escalated|issue#1|build handed-off build
builder-opus|wip-full|-|build skipped -
gate|fail:verify|0123456789abcdef0123456789abcdef01234567|gate failed -
review|changes|pr#1|review changes build
review|pass|pr#1|review pass qa
qa|needs-mouse|pr#1|qa needs-human human
qa-mouse|released|pr#1|qa released -
shipper|merged|pr#1|ship merged done
shipper|blocked:merge|pr#1|ship blocked ship
nhip|lease-skipped|review|schedule skipped -
jared|posted|issue#3|ops info -
EOF

# Every line written above, and one with all optional fields, meets the schema.
: > "$runs"
log review pr#9 pass 1 "sha=abc"
log nhip build-opus dispatched
(cd "$tmp/repo" && git worktree add -q -b t "$tmp/bot-reviewer-20261202T000000" 2>/dev/null; cp -R "$src" "$tmp/bot-reviewer-20261202T000000/factory"
	cd "$tmp/bot-reviewer-20261202T000000" && gh() { :; } && export -f gh && . factory/bin/lib.sh && log_run review pr#9 changes 3)
check "3 lines written" 3 "$(wc -l < "$runs" | tr -d ' ')"
bad="$(jq -r --slurpfile s "$schema" '
	($s[0]) as $S | ($S.properties) as $P
	| [ ($S.required[] as $k | select(has($k)|not) | "missing \($k)"),
	    (select(.schema != $P.schema.const) | "schema"),
	    (select((.time|test($P.time.pattern))|not) | "time"),
	    (select((.role as $v | $P.role.enum | index($v)) == null) | "role \(.role)"),
	    (select((.outcome as $v | $P.outcome.enum | index($v)) == null) | "outcome \(.outcome)"),
	    (select(has("place") and ((.place as $v | $P.place.enum | index($v)) == null)) | "place \(.place)"),
	    (select(has("place") and ((.ref|test("^(pr|issue)#[0-9]+$"))|not)) | "place on \(.ref)"),
	    (select((.rounds|type) != "number" or .rounds < 0 or (.rounds|floor) != .rounds) | "rounds") ]
	| select(length > 0) | join(", ")' "$runs")"
check "all lines meet the schema" "" "$bad"
check "rounds kept" "1 0 3" "$(jq -r .rounds "$runs" | tr '\n' ' ' | sed 's/ $//')"
check "note kept" "sha=abc" "$(jq -r 'select(.ref=="pr#9" and .result=="pass")|.note' "$runs")"
check "ws only inside a bot worktree" "- - bot-reviewer-20261202T000000" "$(jq -r '.ws // "-"' "$runs" | tr '\n' ' ' | sed 's/ $//')"
check "schema copy matches its words" "bot-run-log/1" "$(jq -r .properties.schema.const "$schema")"

echo; [ "$fails" = 0 ] && echo "PASS runlog-test" || { echo "FAIL runlog-test: $fails"; exit 1; }
