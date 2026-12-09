#!/usr/bin/env bash
# Medic precheck: a blocked merge, a failed release, or a gate failure on an approved PR since the last run.
# Nhịp (#118): new errors in nhip/error.log, or a lease released for passing its TTL or a run that never started (run forgot `factory lease done`, run died).
. "$(dirname "$0")/lib.sh"
last="$(cat "$STATE_DIR/medic-last" 2>/dev/null || echo 1970-01-01T00:00:00Z)"
n="$(jq -r --arg s "$last" 'select(.time > $s and ((.station=="shipper" and (.result|startswith("blocked"))) or (.station=="release" and .result=="fail") or (.station=="nhip" and (.result=="lease-ttl" or .result=="lease-unstarted"))))|.ref' "$RUNS" 2>/dev/null | wc -l | tr -d ' ')"
# Only lines starting with an ISO time (`factory tick` writes them); a stray line without a time must not count as a new error forever.
# No error.log yet (Nhịp never failed) means 0: awk on a missing file exits 2, and with pipefail the precheck would fail forever.
e=0; [ ! -f "$STATE_DIR/nhip/error.log" ] || e="$(awk -v s="$last" '$1 ~ /^[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T/ && $1 > s' "$STATE_DIR/nhip/error.log" | wc -l | tr -d ' ')"
[ $((n + e)) -gt 0 ] || exit 1
