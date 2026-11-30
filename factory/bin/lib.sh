#!/usr/bin/env bash
# Shared library for every factory script. Scripts keep the books; agents do the thinking.
set -Eeuo pipefail
# Orca runs bots with a minimal PATH: add Homebrew to get gh.
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
trap 'rc=$?; msg="factory: error $rc at ${BASH_SOURCE[0]##*/}:$LINENO: $BASH_COMMAND"; echo "$msg" >&2; echo "$(date -u +%FT%TZ) $msg" >> "${STATE_DIR:-/tmp}/logs/errors.log" 2>/dev/null' ERR
command -v gh >/dev/null || { echo "factory: gh not found" >&2; exit 1; }
FACTORY_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
REPO_ROOT="$(cd "$FACTORY_DIR/.." && pwd -P)"
# shellcheck source=/dev/null
. "$FACTORY_DIR/config.sh"
# shellcheck source=/dev/null
[ -f "$FACTORY_DIR/project.env" ] && . "$FACTORY_DIR/project.env"
COMMON_DIR="$(git -C "$REPO_ROOT" rev-parse --path-format=absolute --git-common-dir)"
STATE_DIR="$COMMON_DIR/factory"
mkdir -p "$STATE_DIR/logs" "$STATE_DIR/qa" "$STATE_DIR/digest"
RUNS="$STATE_DIR/runs.jsonl"
STAGES="idea design arch ready building review rework qa approved needs-human"

die() { echo "factory: $*" >&2; exit 1; }
# Digest issue: the saved number (FACTORY_DIGEST_ISSUE in project.env) if that issue is still open, else the lowest open issue labeled
# factory:digest. Reads REST (consistent at once), not Search, which can lag a few seconds after an issue is created. Prints the number, empty if none; fails if gh fails.
digest_issue() {
	local n="${FACTORY_DIGEST_ISSUE:-}"
	if [ -n "$n" ] && [ "$(gh api "repos/$FACTORY_REPO/issues/$n" --jq .state 2>/dev/null)" = open ]; then echo "$n"; return 0; fi
	gh api "repos/$FACTORY_REPO/issues?state=open&labels=factory:digest&per_page=100" --jq '[.[]|select(.pull_request|not)|.number]|min // empty'
}
now() { date -u +%Y-%m-%dT%H:%M:%SZ; }

# Change the stage label: remove every other factory:<stage>, then add the new one.
# Labels go through the REST API (issues and PRs share the endpoint). Not `gh pr edit`: gh 2.63 still reads
# Projects (classic), which GitHub removed, so that command always fails.
label_add() { # number label...
	local num="$1" l args=(); shift
	for l in "$@"; do args+=(-f "labels[]=$l"); done
	gh api -X POST "repos/$FACTORY_REPO/issues/$num/labels" "${args[@]}" >/dev/null
}
label_rm() { # number label...  (missing labels are skipped; a read or delete error fails)
	# Explicit `|| return`: when the function is called after `||` or inside `if`, set -e has no effect inside it.
	local num="$1" l cur; shift
	cur="$(gh api "repos/$FACTORY_REPO/issues/$num/labels" --jq '.[].name')" || return 1
	for l in "$@"; do
		grep -qxF "$l" <<<"$cur" || continue
		gh api -X DELETE "repos/$FACTORY_REPO/issues/$num/labels/$(jq -rn --arg l "$l" '$l|@uri')" >/dev/null || return 1
	done
}
set_stage() { # kind(issue|pr) number stage
	local kind="$1" num="$2" stage="$3" rm=() s
	for s in $STAGES; do [ "$s" = "$stage" ] || rm+=("factory:$s"); done
	# The "QA waits for the mouse" mark only lives while the PR is in needs-human for the mouse; any other stage ends it.
	[ "$kind" = pr ] && [ "$stage" != needs-human ] && rm+=(qa:needs-mouse)
	label_add "$num" "factory:$stage"
	label_rm "$num" "${rm[@]}"
	[ "$kind" = issue ] && project_sync "$num" "$stage" || true
}

# A PR QA may use the real mouse on (jq on a PR with .labels): it has the owner's `qa:mouse-ok`, and the PR is at `factory:qa`
# or in `needs-human` with the `qa:needs-mouse` mark that QA itself wrote (only QA writes it, after review passed).
MOUSE_READY='(any(.labels[]; .name=="qa:mouse-ok") and (any(.labels[]; .name=="factory:qa") or (any(.labels[]; .name=="factory:needs-human") and any(.labels[]; .name=="qa:needs-mouse"))))'

# Sync the GitHub Project Status column from labels (no GitHub Actions).
project_sync() { # issue stage
	[ -n "${FACTORY_PROJECT_ID:-}" ] || return 0
	local opt_var item
	opt_var="FACTORY_OPT_$(echo "$2" | tr 'a-z-' 'A-Z_')"
	[ -n "${!opt_var:-}" ] || return 0
	item="$(gh project item-add "$FACTORY_PROJECT_NUMBER" --owner "$FACTORY_OWNER" \
		--url "https://github.com/$FACTORY_REPO/issues/$1" --format json --jq .id 2>/dev/null)" || return 0
	gh project item-edit --id "$item" --project-id "$FACTORY_PROJECT_ID" \
		--field-id "$FACTORY_STATUS_FIELD_ID" --single-select-option-id "${!opt_var}" >/dev/null 2>&1 || true
}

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
log_run() { # station ref result [rounds] [note]
	# ws: the current run's worktree (bot-<station>-<time>), so the Bot Metrics plugin can tie the run's tokens to the right PR/issue.
	local ws; ws="$(basename "$REPO_ROOT")"; case "$ws" in bot-*) ;; *) ws="" ;; esac
	jq -cn --arg t "$(now)" --arg s "$1" --arg r "$2" --arg o "$3" --arg n "${4:-0}" --arg m "${5:-}" --arg w "$ws" \
		'{time:$t,station:$s,ref:$r,result:$o,rounds:($n|tonumber? // 0),note:$m} + (if $w == "" then {} else {ws:$w} end)' >> "$RUNS"
}
