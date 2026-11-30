#!/usr/bin/env bash
# Tests improver-mark.sh in a temp repo (never touches the real $STATE). Run when the Improver mark changes:
# bash factory/tests/improver-mark-test.sh
set -Eeuo pipefail
src="$(cd "$(dirname "$0")/.." && pwd -P)"
tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT
git -C "$tmp" init -q && cp -R "$src" "$tmp/factory"
cd "$tmp"
st="$(git rev-parse --path-format=absolute --git-common-dir)/factory"
fail() { echo "FAIL: $*" >&2; exit 1; }
# A run that opens no issue: begin then mark → mark = the run's start time.
factory/bin/improver-mark.sh begin; t0="$(cat "$st/improver-start")"; sleep 1
factory/bin/improver-mark.sh
[ "$(cat "$st/improver-last")" = "$t0" ] || fail "the mark must equal the run's start time"
# An event during the run (after begin) is still newer than the mark → has-improve.sh sees it next time.
factory/bin/improver-mark.sh begin; sleep 1
ev="$(date -u +%FT%TZ)"; sleep 1
factory/bin/improver-mark.sh
[[ "$ev" > "$(cat "$st/improver-last")" ]] || fail "an event during the run must be newer than the mark"
# Two overlapping runs (A begin, B begin, A closes, event, B closes): the event is still newer than the mark.
factory/bin/improver-mark.sh begin; sleep 1
factory/bin/improver-mark.sh begin; sleep 1
factory/bin/improver-mark.sh
ev="$(date -u +%FT%TZ)"; sleep 1
factory/bin/improver-mark.sh
[[ "$ev" > "$(cat "$st/improver-last")" ]] || fail "overlapping runs: an event during the run must be newer than the mark"
# A run that skipped begin: no new mark.
before="$(cat "$st/improver-last")"; sleep 1
factory/bin/improver-mark.sh
[ "$(cat "$st/improver-last")" = "$before" ] || fail "without begin the old mark stays"
echo "ok"
