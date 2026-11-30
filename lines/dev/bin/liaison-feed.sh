#!/usr/bin/env bash
# Data for Jared: PRs merged since the last update (with their issue and QA report), work in progress,
# and unhandled marketing feedback. Prints JSON.
. "$(dirname "$0")/lib.sh"
since="$(cat "$STATE_DIR/jared-last" 2>/dev/null || date -u -v-7d +%Y-%m-%dT%H:%M:%SZ)"
merged="$(gh pr list -R "$FACTORY_REPO" --state merged --search "merged:>=$since" --limit 50 \
	--json number,title,body,mergedAt,labels,url)"
qa="$(for n in $(echo "$merged" | jq -r '.[].number'); do
	gh pr view "$n" -R "$FACTORY_REPO" --json number,comments --jq '{number, qa: ([.comments[].body|select(test("<!-- factory:qa:"))]|last // "")}'
done | jq -s .)"
wip="$(gh issue list -R "$FACTORY_REPO" --state open --search 'label:factory:building,factory:review,factory:qa,factory:approved' --json number,title --limit 50)"
fb="$(gh issue list -R "$FACTORY_REPO" --state open --label from:marketing --json number,title,body,labels,url --limit 50 \
	--jq '[.[]|select([.labels[].name]|index("liaison:triaged")|not)]')"
newc="$( [ -n "${FACTORY_LIAISON_ISSUE:-}" ] && gh issue view "$FACTORY_LIAISON_ISSUE" -R "$FACTORY_REPO" --json comments \
	--jq "[.comments[]|select(.createdAt > \"$since\" and (.body|test(\"<!-- jared -->\")|not))|{author:.author.login,body,createdAt,url}]" || echo '[]')"
jq -n --arg since "$since" --argjson merged "$merged" --argjson qa "$qa" --argjson wip "$wip" --argjson fb "$fb" --argjson newc "$newc" \
	'{since:$since, shipped:$merged, qa_reports:$qa, in_progress:$wip, marketing_feedback_issues:$fb, marketing_comments_on_liaison_issue:$newc}'
