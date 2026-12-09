#!/usr/bin/env bash
# Helpers of the dev line (issues → PRs → review → QA → ship), sourced by factory/bin/lib.sh. Not run on its own.
mkdir -p "$STATE_DIR/qa" "$STATE_DIR/digest"

# A PR QA may use the real mouse on (jq on a PR with .labels): it has the owner's `qa:mouse-ok`, and the PR is at `factory:qa`
# or in `needs-human` with the `qa:needs-mouse` mark that QA itself wrote (only QA writes it, after review passed).
MOUSE_READY='(any(.labels[]; .name=="qa:mouse-ok") and (any(.labels[]; .name=="factory:qa") or (any(.labels[]; .name=="factory:needs-human") and any(.labels[]; .name=="qa:needs-mouse"))))'

item_of_pr() { # pr -> the issue it belongs to: the mark <!-- factory:item=N --> in its body, else its first `Closes #N`; prints nothing if none.
	# The rule of ports.item_in, in bash until verdict.sh and ship.sh are ported. It reads only the PR body.
	local body n
	body="$(gh pr view "$1" -R "$FACTORY_REPO" --json body --jq .body)" || return 1
	n="$(printf '%s\n' "$body" | grep -oE 'factory:item=[A-Za-z0-9_-]+' | head -1 | cut -d= -f2 || true)"
	[ -n "$n" ] || n="$(printf '%s\n' "$body" | grep -ioE '(closes|fixes|resolves)[[:space:]]+#[0-9]+' | head -1 | grep -oE '[0-9]+' || true)"
	printf '%s' "$n"
}
lane_of() { # kind num -> opus|sonnet
	gh "$1" view "$2" -R "$FACTORY_REPO" --json labels --jq '[.labels[].name|select(startswith("builder:"))][0] // "builder:opus" | sub("builder:";"")'
}
pr_stages() { # pr -> the PR's factory:* stages, comma separated (empty if none)
	gh api "repos/$FACTORY_REPO/issues/$1/labels" --jq '[.[].name|select(startswith("factory:"))|ltrimstr("factory:")]|join(",")'
}
head_status() { # sha -> success|failure|pending|none
	gh api "repos/$FACTORY_REPO/commits/$1/statuses" --jq "[.[]|select(.context==\"$FACTORY_STATUS_CONTEXT\")][0].state // \"none\""
}
