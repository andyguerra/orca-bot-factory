#!/usr/bin/env bash
# Helpers of the dev line (issues → PRs → review → QA → ship), sourced by factory/bin/lib.sh. Not run on its own.
mkdir -p "$STATE_DIR/qa" "$STATE_DIR/digest"

item_of_pr() { # pr -> the issue it belongs to: the mark <!-- factory:item=N --> in its body, else its first `Closes #N`; prints nothing if none.
	# The rule of ports.item_in, in bash until ship.sh is ported. It reads only the PR body.
	local body n
	body="$(gh pr view "$1" -R "$FACTORY_REPO" --json body --jq .body)" || return 1
	n="$(printf '%s\n' "$body" | grep -oE 'factory:item=[A-Za-z0-9_-]+' | head -1 | cut -d= -f2 || true)"
	[ -n "$n" ] || n="$(printf '%s\n' "$body" | grep -ioE '(closes|fixes|resolves)[[:space:]]+#[0-9]+' | head -1 | grep -oE '[0-9]+' || true)"
	printf '%s' "$n"
}
head_status() { # sha -> success|failure|pending|none
	gh api "repos/$FACTORY_REPO/commits/$1/statuses" --jq "[.[]|select(.context==\"$FACTORY_STATUS_CONTEXT\")][0].state // \"none\""
}
