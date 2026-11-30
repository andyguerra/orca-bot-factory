#!/usr/bin/env bash
# The lease of a run dispatched by Nhịp (#118, $STATE/nhip/<key>.lease; key is the first column of factory/stations.tsv).
# <lease> is the value of the prompt's "Lease: <key>:<at>" line; <at> is the lease file's `at` field, unique per run.
#   lease.sh start <lease>   called by bot-workspace.sh in RUN.md step 1: marks `started` so tick.sh knows the run began.
#   lease.sh done <lease>    RUN.md step 5, even on NO_REPLY or a failed run: releases the lease so the next tick can dispatch this station.
# No lease, or the lease belongs to another run (<at> differs: this run was released for passing its TTL or running out of limit
# and the station dispatched a new run): do nothing.
. "$(dirname "$0")/lib.sh"
cmd="${1:?start|done}"; tok="${2:?<key>:<at>}"; key="${tok%%:*}"; at="${tok#*:}"
case "$key" in '' | *[!a-z0-9-]*) die "invalid lease key: $tok" ;; esac
case "$at" in '' | *[!0-9]*) die "lease must look like <key>:<at>: $tok" ;; esac
f="$STATE_DIR/nhip/$key.lease"
[ -f "$f" ] || exit 0
[ "$(jq -r '.at' "$f" 2>/dev/null || true)" = "$at" ] || exit 0
case "$cmd" in
start) jq -c --arg t "$(now)" '.started = $t' "$f" >"$f.tmp.$$" && mv "$f.tmp.$$" "$f" ;;
done) rm -f "$f" ;;
*) die "command must be start or done" ;;
esac
