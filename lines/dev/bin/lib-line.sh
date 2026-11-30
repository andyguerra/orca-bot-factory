#!/usr/bin/env bash
# Helpers of the dev line (issues → PRs → review → QA → ship), sourced by factory/bin/lib.sh. Not run on its own.
mkdir -p "$STATE_DIR/qa" "$STATE_DIR/digest"

# A PR QA may use the real mouse on (jq on a PR with .labels): it has the owner's `qa:mouse-ok`, and the PR is at `factory:qa`
# or in `needs-human` with the `qa:needs-mouse` mark that QA itself wrote (only QA writes it, after review passed).
MOUSE_READY='(any(.labels[]; .name=="qa:mouse-ok") and (any(.labels[]; .name=="factory:qa") or (any(.labels[]; .name=="factory:needs-human") and any(.labels[]; .name=="qa:needs-mouse"))))'

# gh 2.63 has no closingIssuesReferences field in `pr view`, so ask GraphQL directly.
issue_of_pr() { gh api graphql -F o="${FACTORY_REPO%/*}" -F r="${FACTORY_REPO#*/}" -F n="$1" -f query='query($o:String!,$r:String!,$n:Int!){repository(owner:$o,name:$r){pullRequest(number:$n){closingIssuesReferences(first:1){nodes{number}}}}}' --jq '.data.repository.pullRequest.closingIssuesReferences.nodes[0].number // empty'; }
lane_of() { # kind num -> opus|sonnet
	gh "$1" view "$2" -R "$FACTORY_REPO" --json labels --jq '[.labels[].name|select(startswith("builder:"))][0] // "builder:opus" | sub("builder:";"")'
}
pr_stages() { # pr -> the PR's factory:* stages, comma separated (empty if none)
	gh api "repos/$FACTORY_REPO/issues/$1/labels" --jq '[.[].name|select(startswith("factory:"))|ltrimstr("factory:")]|join(",")'
}
head_status() { # sha -> success|failure|pending|none
	gh api "repos/$FACTORY_REPO/commits/$1/statuses" --jq "[.[]|select(.context==\"$FACTORY_STATUS_CONTEXT\")][0].state // \"none\""
}
deps_open() { # issue -> the open #N on the body's "Depends on" line (older issues: "Phụ thuộc") (one number per line; prints nothing if none)
	# If the body or a state cannot be read (network, 5xx, #N missing), report it and return 1: unverified never counts as closed.
	local body d st
	body="$(gh issue view "$1" -R "$FACTORY_REPO" --json body --jq .body)" || { echo "factory: could not read #$1 to check dependencies" >&2; return 1; }
	for d in $(printf '%s\n' "$body" | { grep -iE 'depends on|phụ thuộc|PHỤ THUỘC' || true; } | { grep -oE '#[0-9]+' || true; } | tr -d '#' | sort -un); do
		[ "$d" != "$1" ] || continue
		st="$(gh issue view "$d" -R "$FACTORY_REPO" --json state --jq .state)" || { echo "factory: could not read the state of #$d (dependency of #$1)" >&2; return 1; }
		case "$st" in CLOSED|MERGED) ;; *) echo "$d" ;; esac
	done
}
ready_issues() { # lane -> the lane's ready issue numbers, lowest first
	gh issue list -R "$FACTORY_REPO" --state open --label factory:ready --label "builder:$1" --author "$FACTORY_OWNER" --json number --jq 'sort_by(.number)[].number'
}
