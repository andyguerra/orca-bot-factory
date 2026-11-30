#!/usr/bin/env bash
# Shipper: merges factory:approved PRs when the gate is green on that exact HEAD. Never merges any other PR.
. "$(dirname "$0")/lib.sh"
# jq on a PR with .labels and .comments -> the SHA in the hidden mark `<!-- factory:<station>:pass sha=<40 hex> -->` that opens
# the last `pass` comment of the deciding station, or "" if none. A mark quoted inside another comment does not count.
APPROVED_SHA_JQ='(if any(.labels[]; .name=="qa:skip") then "review" else "qa" end) as $st
	| [.comments[].body | select(test("\\A<!-- factory:" + $st + ":pass[ -]"))] | last // ""
	| [capture("\\A<!-- factory:[a-z]+:pass sha=(?<s>[0-9a-f]{40}) -->").s] | first // ""'
# A new HEAD that adds only clean main merges on top of the approved commit → the PR's own change is the same, keep the approval
# (owner's call on 30/11: 13 PRs had to go through review/QA again only because of a main merge). Conditions, any miss voids it:
#   - the approved commit is an ancestor of HEAD;
#   - every commit on the first-parent path from HEAD back to it is a merge with exactly 2 parents, the second on origin/<base>;
#   - each merge's tree equals the tree git merges on its own (`git merge-tree`): no conflicts, no hand edits in the merge.
# A rebase, a plain commit, or a hand-edited merge still needs a fresh review. The gate must still be green on the new HEAD.
carried() { # pr approved_sha head_sha
	local pr="$1" appr="$2" sha="$3" c p1 p2 n=0 tree
	[[ "$appr" =~ ^[0-9a-f]{40}$ ]] || return 1
	git -C "$REPO_ROOT" fetch -q origin "refs/pull/$pr/head" "$FACTORY_BASE" 2>/dev/null || true
	git -C "$REPO_ROOT" cat-file -e "$sha^{commit}" 2>/dev/null && git -C "$REPO_ROOT" cat-file -e "$appr^{commit}" 2>/dev/null || return 1
	git -C "$REPO_ROOT" merge-base --is-ancestor "$appr" "$sha" 2>/dev/null || return 1
	c="$sha"
	while [ "$c" != "$appr" ]; do
		n=$((n + 1)); [ "$n" -le 20 ] || return 1
		set -- $(git -C "$REPO_ROOT" rev-list --parents -n 1 "$c")
		[ "$#" -eq 3 ] || return 1 # not a 2-parent merge
		p1="$2" p2="$3"
		git -C "$REPO_ROOT" merge-base --is-ancestor "$p2" "origin/$FACTORY_BASE" 2>/dev/null || return 1
		tree="$(git -C "$REPO_ROOT" merge-tree --write-tree "$p1" "$p2" 2>/dev/null | head -n1)" || return 1
		[ -n "$tree" ] && [ "$tree" = "$(git -C "$REPO_ROOT" rev-parse "$c^{tree}")" ] || return 1
		c="$p1"
	done
	[ "$n" -gt 0 ]
}
for pr in $(gh pr list -R "$FACTORY_REPO" --state open --label factory:approved --json number --jq '.[].number'); do
	sha="$(gh pr view "$pr" -R "$FACTORY_REPO" --json headRefOid --jq .headRefOid)"
	# Approved SHA = the SHA in the last `pass` verdict of the deciding station (QA; review for a `qa:skip` PR).
	appr="$(gh pr view "$pr" -R "$FACTORY_REPO" --json labels,comments --jq "$APPROVED_SHA_JQ" || true)"
	if [ "$appr" != "$sha" ] && carried "$pr" "$appr" "$sha"; then
		gh pr comment "$pr" -R "$FACTORY_REPO" --body "HEAD ${sha:0:12} is the approved commit ${appr:0:12} plus clean merges of \`$FACTORY_BASE\` only (merged by git, no hand edits): the approval stands; only the gate must be green on this HEAD." >/dev/null
		log_run shipper "pr#$pr" "carried" 0 "approved ${appr:0:12} → HEAD ${sha:0:12} (clean merge of $FACTORY_BASE)"
		appr="$sha"
	fi
	if [ "$appr" != "$sha" ]; then
		# Not counted as a `changes` round: the PR just goes back to review to approve this HEAD.
		set_stage pr "$pr" review; issue="$(issue_of_pr "$pr")"; [ -z "$issue" ] || set_stage issue "$issue" review
		shown="${appr:0:12}"
		gh pr comment "$pr" -R "$FACTORY_REPO" --body "→ **review**: current HEAD ${sha:0:12} differs from the approved commit ${shown:-(no SHA found in the verdict)}; not merged, this HEAD needs review/QA again." >/dev/null
		log_run shipper "pr#$pr" "blocked:unapproved-head" 0 "HEAD ${sha:0:12} != approved ${appr:-none}"; echo "PR=$pr BLOCKED head not approved"; continue
	fi
	if [ "$(head_status "$sha")" != success ]; then
		set_stage pr "$pr" needs-human; log_run shipper "pr#$pr" "blocked:gate-not-green"; echo "PR=$pr BLOCKED gate"; continue
	fi
	# --match-head-commit: merge only the commit that passed the gate; if HEAD changes midway gh refuses and base stays as it was.
	if gh pr merge "$pr" -R "$FACTORY_REPO" --squash --delete-branch --match-head-commit "$sha" >/dev/null 2>&1; then
		log_run shipper "pr#$pr" merged; echo "PR=$pr MERGED"
	elif now_sha="$(gh pr view "$pr" -R "$FACTORY_REPO" --json headRefOid --jq .headRefOid)" && [ "$now_sha" != "$sha" ]; then
		set_stage pr "$pr" review
		gh pr comment "$pr" -R "$FACTORY_REPO" --body "→ **review**: HEAD changed from ${sha:0:12} to ${now_sha:0:12} after passing the gate; not merged, the new HEAD needs another look." >/dev/null
		log_run shipper "pr#$pr" "blocked:head-changed"; echo "PR=$pr BLOCKED head changed"
	else
		set_stage pr "$pr" needs-human; log_run shipper "pr#$pr" "blocked:merge"; echo "PR=$pr BLOCKED merge (conflict?)"
	fi
done
git -C "$FACTORY_MAIN_CHECKOUT" fetch -q origin 2>/dev/null || true
