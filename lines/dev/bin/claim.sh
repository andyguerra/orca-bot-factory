#!/usr/bin/env bash
# The builder takes work. Prints MODE=new|rework, ISSUE, PR, BRANCH. Work sent back comes first.
. "$(dirname "$0")/lib.sh"
lane="${1:?lane opus|sonnet}"
# Lock per lane: the WIP check and the building label must be atomic, or several runs at once all see "room left".
# lockf holds a kernel lock on the file for the whole run and drops it when the process dies, so no stale lock is left.
# -k keeps the file (deleting it would let a run waiting on the old inode and a run creating a new file both get in). Waits up to 30 seconds.
[ -n "${CLAIM_LOCKED:-}" ] || CLAIM_LOCKED=1 exec lockf -k -t 30 "$STATE_DIR/claim-$lane.lock" "$0" "$@"
pr="$(gh pr list -R "$FACTORY_REPO" --state open --label factory:rework --label "builder:$lane" --json number,headRefName --jq 'sort_by(.number)[0] // empty | "\(.number) \(.headRefName)"')"
if [ -n "$pr" ]; then
	set -- $pr
	issue="$(issue_of_pr "$1")"
	set_stage pr "$1" building >/dev/null 2>&1 || true
	echo "MODE=rework"; echo "PR=$1"; echo "ISSUE=$issue"; echo "BRANCH=$2"
	log_run "builder-$lane" "pr#$1" claimed-rework
	exit 0
fi
wip_var="FACTORY_WIP_$(echo "$lane" | tr a-z A-Z)"
# Read REST (consistent at once), not gh issue list, which uses Search and can lag a few seconds after the previous run labels.
building="$(gh api "repos/$FACTORY_REPO/issues?state=open&labels=factory:building,builder:$lane&per_page=100" --jq '[.[]|select(.pull_request|not)]|length')"
if [ "$building" -ge "${!wip_var:-1}" ]; then
	log_run "builder-$lane" "-" wip-full 0 "building=$building"
	die "WIP full ($building/${!wip_var:-1}) for lane $lane"
fi
issue="" unknown=""
for n in $(ready_issues "$lane"); do
	if ! waits="$(deps_open "$n" | sed 's/^/#/' | paste -sd, -)"; then
		unknown="$unknown #$n"; log_run "builder-$lane" "issue#$n" deps-error 0 "could not read dependencies"; continue
	fi
	if [ -z "$waits" ]; then issue="$n"; break; fi
	log_run "builder-$lane" "issue#$n" skipped-deps 0 "waiting for $waits"
done
[ -n "$issue" ] || die "no work for lane $lane${unknown:+ (could not verify the dependencies of$unknown)}"
title="$(gh issue view "$issue" -R "$FACTORY_REPO" --json title --jq .title)"
slug="$(printf '%s' "$title" | LC_ALL=C tr -c 'A-Za-z0-9' '-' | tr 'A-Z' 'a-z' | tr -s '-' | sed 's/^-//;s/-$//' | cut -c1-40)"; slug="${slug:-issue-$issue}"
set_stage issue "$issue" building
gh issue edit "$issue" -R "$FACTORY_REPO" --add-assignee "$FACTORY_OWNER" >/dev/null || true
gh issue comment "$issue" -R "$FACTORY_REPO" --body "🔨 Builder·$lane claimed this at $(now)." >/dev/null
echo "MODE=new"; echo "ISSUE=$issue"; echo "PR="; echo "BRANCH=factory/$issue-$slug"
log_run "builder-$lane" "issue#$issue" claimed
