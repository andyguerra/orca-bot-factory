#!/usr/bin/env bash
# QA batch precheck: the `qa:batch` queue holds FACTORY_QA_BATCH_SIZE PRs, or the oldest PR has waited over FACTORY_QA_BATCH_MAX_DAYS days.
# Prints the PR list (number, title) when it is time.
. "$(dirname "$0")/lib.sh"
q="$(gh pr list -R "$FACTORY_REPO" --state all --label qa:batch --limit 100 --json number,title,mergedAt,closedAt,createdAt \
	--jq '[.[] | select(.closedAt == null or .mergedAt != null)] | sort_by(.mergedAt // .createdAt)')"
n="$(echo "$q" | jq length)"; [ "$n" -gt 0 ] || exit 1
oldest="$(echo "$q" | jq -r '.[0] | (.mergedAt // .createdAt)')"
age=$(( ( $(date -u +%s) - $(date -u -j -f '%Y-%m-%dT%H:%M:%SZ' "$oldest" +%s) ) / 86400 ))
[ "$n" -ge "${FACTORY_QA_BATCH_SIZE:-5}" ] || [ "$age" -ge "${FACTORY_QA_BATCH_MAX_DAYS:-3}" ] || exit 1
echo "$q" | jq -r '.[] | "#\(.number) \(.title)"'
