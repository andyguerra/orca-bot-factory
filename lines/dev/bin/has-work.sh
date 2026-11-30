#!/usr/bin/env bash
# Builder precheck: exit 0 when there is work for the lane (opus|sonnet).
. "$(dirname "$0")/lib.sh"
lane="${1:?lane opus|sonnet}"
git -C "$REPO_ROOT" fetch -q origin 2>/dev/null || true
rework="$(gh pr list -R "$FACTORY_REPO" --state open --label factory:rework --label "builder:$lane" --json number --jq length)"
[ "$rework" -gt 0 ] && exit 0
wip_var="FACTORY_WIP_$(echo "$lane" | tr a-z A-Z)"
building="$(gh issue list -R "$FACTORY_REPO" --state open --label factory:building --label "builder:$lane" --json number --jq length)"
[ "$building" -lt "${!wip_var:-1}" ] || exit 1
for n in $(ready_issues "$lane"); do
	waits="$(deps_open "$n")" || continue # lookup error: deps_open already reported it, the issue waits for a later run
	[ -n "$waits" ] || exit 0
done
exit 1
