#!/usr/bin/env bash
# Opens the PR (or sends an existing PR back to review). Requires a green gate on HEAD.
# The builder writes a reader summary to $STATE_DIR/summary-<issue>.md before calling it.
. "$(dirname "$0")/lib.sh"
issue="${1:?issue number}"
cd "$(git rev-parse --show-toplevel)"
sha="$(git rev-parse HEAD)"
[ "$(head_status "$sha")" = success ] || die "gate not green on $sha; run factory/bin/gate.sh"
branch="$(git rev-parse --abbrev-ref HEAD)"
lane="$(lane_of issue "$issue")"
pr="$(gh pr list -R "$FACTORY_REPO" --head "$branch" --state open --json number --jq '.[0].number // empty')"
if [ -z "$pr" ]; then
	summary="$STATE_DIR/summary-$issue.md"; [ -f "$summary" ] || echo "(the Builder wrote no summary)" > "$summary"
	title="$(gh issue view "$issue" -R "$FACTORY_REPO" --json title --jq .title)"
	body="$(printf 'Closes #%s\n\n%s\n\n---\nBuilder·%s · gate `%s` green on %s\n' "$issue" "$(cat "$summary")" "$lane" "$FACTORY_STATUS_CONTEXT" "${sha:0:12}")"
	url="$(gh pr create -R "$FACTORY_REPO" --base "$FACTORY_BASE" --head "$branch" --title "$title" --body "$body" --label "builder:$lane")"
	pr="${url##*/}"
fi
size="$(gh issue view "$issue" -R "$FACTORY_REPO" --json labels --jq '[.labels[].name|select(startswith("size:"))][0] // empty')"
[ -n "$size" ] && label_add "$pr" "$size" || true
set_stage pr "$pr" review
set_stage issue "$issue" review
log_run "builder-$lane" "pr#$pr" opened
echo "PR=$pr"
