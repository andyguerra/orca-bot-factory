#!/usr/bin/env bash
# Routing by outcome: work stuck at builder:sonnet moves to builder:opus (once, never chosen up front by guessing).
#   escalate.sh <issue> "<reason>" [pr]
# With a PR: the PR goes to rework with label builder:opus, and Opus carries on from that branch.
# No PR yet (gate failed on new work): a branch with commits gets a rework PR for Opus; an empty branch sends the issue back to ready for Opus.
# Already opus: there is no higher tier; the script fails so the caller moves it to needs-human.
. "$(dirname "$0")/lib.sh"
issue="${1:?issue}"; why="${2:?reason}"; pr="${3:-}"
lane="$(lane_of issue "$issue")"
[ "$lane" = sonnet ] || die "issue #$issue is already builder:$lane, no higher tier"
swap() { label_add "$2" builder:opus routed:escalated; label_rm "$2" builder:sonnet; }
swap issue "$issue"
if [ -z "$pr" ]; then
	branch="$(git rev-parse --abbrev-ref HEAD 2>/dev/null || true)"
	pr="$(gh pr list -R "$FACTORY_REPO" --head "$branch" --state open --json number --jq '.[0].number // empty' 2>/dev/null || true)"
	if [ -z "$pr" ] && [ -n "$branch" ] && [ "$branch" != "$FACTORY_BASE" ] && [ "$(git rev-list --count "origin/$FACTORY_BASE..HEAD" 2>/dev/null || echo 0)" -gt 0 ]; then
		git push -q -u origin "$branch"
		title="$(gh issue view "$issue" -R "$FACTORY_REPO" --json title --jq .title)"
		url="$(gh pr create -R "$FACTORY_REPO" --base "$FACTORY_BASE" --head "$branch" --title "$title" --label builder:opus --label routed:escalated \
			--body "$(printf 'Closes #%s\n\nBuilder Sonnet did not finish (%s); Opus continues on this branch.\n' "$issue" "$why")")"
		pr="${url##*/}"
	fi
fi
if [ -n "$pr" ]; then
	swap pr "$pr"
	size="$(gh issue view "$issue" -R "$FACTORY_REPO" --json labels --jq '[.labels[].name|select(startswith("size:"))][0] // empty')"
	[ -n "$size" ] && label_add "$pr" "$size" || true
	set_stage pr "$pr" rework; set_stage issue "$issue" building
else
	set_stage issue "$issue" ready
fi
gh issue comment "$issue" -R "$FACTORY_REPO" --body "⬆️ Escalated from Builder Sonnet to Builder Opus: $why" >/dev/null
log_run builder-sonnet "issue#$issue" escalated 0 "$why"
echo "ESCALATED issue=$issue pr=${pr:-none}"
