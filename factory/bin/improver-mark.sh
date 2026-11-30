#!/usr/bin/env bash
# The Improver's mark. `improver-mark.sh begin`: records the run's start time (at the start).
# `improver-mark.sh`: at the end, sets `improver-last` = the run's start time, whether or not it opened an issue.
# No start time (another run already closed it, or begin was skipped): keep the old mark; at worst one more run wakes up.
# Using the start time means events during the run still trigger has-improve.sh next time.
. "$(dirname "$0")/lib.sh"
start="$STATE_DIR/improver-start"
if [ "${1:-}" = begin ]; then
	now > "$start"
elif [ -f "$start" ]; then
	mv "$start" "$STATE_DIR/improver-last"
fi
