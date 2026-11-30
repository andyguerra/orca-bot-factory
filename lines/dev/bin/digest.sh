#!/usr/bin/env bash
# Daily digest: posts a comment on the digest issue (GitHub mobile notifies you).
. "$(dirname "$0")/lib.sh"
digest="$(digest_issue)"
[ -n "$digest" ] || die "no digest issue (label factory:digest): run factory/bin/setup-github.sh"
since="$(date -u -v-1d +%Y-%m-%dT%H:%M:%SZ 2>/dev/null || date -u -d '1 day ago' +%Y-%m-%dT%H:%M:%SZ)"
out="$STATE_DIR/digest/$(date +%F).md"
{
	echo "## 📋 Digest $(date '+%Y-%m-%d')"
	echo; echo "**Shipped**"
	gh pr list -R "$FACTORY_REPO" --state merged --search "merged:>=$since label:builder:opus,builder:sonnet" --json number,title --jq '.[]|"- #\(.number) \(.title)"' || true
	echo; echo "**Waiting on the owner**"
	gh issue list -R "$FACTORY_REPO" --state open --label factory:needs-human --json number,title --jq '.[]|"- #\(.number) \(.title)"' || true
	gh pr list -R "$FACTORY_REPO" --state open --label factory:needs-human --json number,title --jq '.[]|"- PR #\(.number) \(.title)"' || true
	gh issue list -R "$FACTORY_REPO" --state open --label factory:design --json number,title --jq '.[]|"- 🎨 #\(.number) \(.title) (design to be chosen)"' || true
	gh issue list -R "$FACTORY_REPO" --state open --label factory:arch --json number,title --jq '.[]|"- 🏛 #\(.number) \(.title) (architecture to be closed)"' || true
	echo; echo "**In the pipeline**"
	for s in ready building review qa approved; do
		c="$(gh issue list -R "$FACTORY_REPO" --state open --label "factory:$s" --json number --jq length)"; echo "- $s: $c"
	done
	echo; echo "**Run 24h qua**"
	jq -r --arg s "$since" 'select(.time >= $s) | "\(.station) \(.result)"' "$RUNS" 2>/dev/null | sort | uniq -c | sed 's/^ */- /' || true
} > "$out"
gh issue comment "$digest" -R "$FACTORY_REPO" --body-file "$out" >/dev/null
cat "$out"
