#!/usr/bin/env bash
# Tests still-mine.sh and verdict.sh's stage guard with a fake gh, on a copy of factory/ in a temp repo.
# Run when either changes: bash factory/tests/still-mine-test.sh
set -uo pipefail
src="$(cd "$(dirname "$0")/.." && pwd -P)"
tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT
git init -q "$tmp/repo" && cp -R "$src" "$tmp/repo/factory"
bin="$tmp/repo/factory/bin"; runs="$tmp/repo/.git/factory/runs.jsonl"
export LABELS="$tmp/labels"   # the fake PR's labels, one per line
fails=0
check() { if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "FAIL $1: expected '$2', got '$3'"; fails=$((fails+1)); fi; }
# The fake gh returns raw label names; lib's --jq runs on real JSON, so fake the right JSON shape:
gh() { [ -z "${GH_FAIL:-}" ] || { echo "HTTP 401: Bad credentials" >&2; return 1; }
	[ "$1 ${2:-}" = "api repos/acme/app/issues/7/labels" ] || { echo "fake gh: unknown '$*'" >&2; return 1; }
	local q=""; while [ $# -gt 0 ]; do [ "$1" = --jq ] && q="$2"; shift; done
	jq -R '{name:.}' "$LABELS" | jq -s . | jq -r "$q"; }
export -f gh
setlabels() { printf '%s\n' "$@" >"$LABELS"; }
mkdir -p "$(dirname "$runs")"; : >"$runs"

# K1: still at the stage → exit 0, silent, no log.
setlabels factory:review size:S
out="$("$bin/still-mine.sh" 7 review review 2>&1)"; check "K1 still in review: exits 0" 0 "$?"
check "K1 silent" "" "$out"; check "K1 no log" 0 "$(wc -l <"$runs" | tr -d ' ')"

# K2: moved to another stage → non-zero exit and a stale log "before a heavy step".
setlabels factory:qa size:S
out="$("$bin/still-mine.sh" 7 review review 2>&1)"; check "K2 moved to qa: exits 1" 1 "$?"
check "K2 logs stale before a heavy step" 1 "$(jq -s '[.[]|select(.result=="stale" and .station=="review" and .ref=="pr#7" and (.note|contains("before a heavy step")))]|length' "$runs")"
case "$out" in *"no longer review"*) ok=yes ;; *) ok=no ;; esac; check "K2 prints why" yes "$ok"

# K4: no factory:* label → non-zero exit, reason "no stage".
setlabels size:S
out="$("$bin/still-mine.sh" 7 qa qa 2>&1)"; check "K4 no stage: exits 1" 1 "$?"
case "$out" in *"no stage"*) ok=yes ;; *) ok=no ;; esac; check "K4 reason no stage" yes "$ok"

# K3: verdict.sh still refuses when the PR left the stage, with its message and log line.
setlabels factory:qa
: >"$runs"
out="$("$bin/verdict.sh" 7 review pass 2>&1)"; check "K3 verdict refuses" 1 "$?"
case "$out" in *"PR #7 is at 'qa', no longer review: another run already finished it. No verdict written; stopping this run."*) ok=yes ;; *) ok=no ;; esac
check "K3 message" yes "$ok"
check "K3 stale log" "PR is at 'qa', no longer review" "$(jq -s -r '.[0]|select(.result=="stale")|.note' "$runs")"

# K5: labels unreadable (gh fails) → exit 2, report "could not read the stage", no stale log.
: >"$runs"
out="$(GH_FAIL=1 "$bin/still-mine.sh" 7 review review 2>&1)"; check "K5 gh fails: exits 2" 2 "$?"
case "$out" in *"could not read the stage"*) ok=yes ;; *) ok=no ;; esac; check "K5 reports could not read the stage" yes "$ok"
check "K5 no log" 0 "$(wc -l <"$runs" | tr -d ' ')"

[ "$fails" -eq 0 ] && echo "PASS" || { echo "$fails failed"; exit 1; }
