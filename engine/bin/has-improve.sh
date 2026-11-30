#!/usr/bin/env bash
# Improver precheck: new feedback, or an incident since the last run.
. "$(dirname "$0")/lib.sh"
fb="$(gh issue list -R "$FACTORY_REPO" --state open --label factory:feedback --json number --jq length)"
fbp="$(gh pr list -R "$FACTORY_REPO" --state open --label factory:feedback --json number --jq length)"
[ $((fb + fbp)) -gt 0 ] && exit 0
last="$(cat "$STATE_DIR/improver-last" 2>/dev/null || echo 1970-01-01T00:00:00Z)"
n="$(jq -r --arg s "$last" 'select(.time > $s and (.result|test("stuck|needs-human|noship|fail|blocked|revert")))|.ref' "$RUNS" 2>/dev/null | wc -l | tr -d ' ')"
[ "$n" -gt 0 ] || exit 1
