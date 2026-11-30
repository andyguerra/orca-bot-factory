#!/usr/bin/env bash
# A station's verdict on a PR. station: review|qa|design. verdict: pass|changes|needs-human|noship,
# and needs-mouse (QA only): like needs-human, plus the `qa:needs-mouse` mark so a later QA run picks it up when the owner adds `qa:mouse-ok`.
# The report body is read from a (markdown) file to keep its formatting.
. "$(dirname "$0")/lib.sh"
pr="${1:?pr}"; station="${2:?station}"; verdict="${3:?verdict}"; report="${4:-}"
[ "$verdict" != needs-mouse ] || [ "$station" = qa ] || die "only QA may give needs-mouse"
# Guard: only give a verdict while the PR is still at the station's stage. A run that hung (e.g. Codex ran out of limit and
# Orca let it continue later) may wake up after the fallback lane finished; then it must not change the stage.
case "$station" in review|qa|design) want="$station" ;; *) want="" ;; esac
if [ -n "$want" ]; then
	cur="$(pr_stages "$pr")"
	case ",$cur," in *",$want,"*) ;; *)
		log_run "$station" "pr#$pr" "stale" "" "PR is at '$cur', no longer $want"
		die "PR #$pr is at '${cur:-no stage}', no longer $want: another run already finished it. No verdict written; stopping this run." ;;
	esac
fi
issue="$(issue_of_pr "$pr")"
# A hidden mark records the PR's HEAD SHA at verdict time so the Shipper merges only the approved commit.
# If HEAD cannot be read, stop before writing anything: a verdict without a SHA can never ship.
head_sha="$(gh pr view "$pr" -R "$FACTORY_REPO" --json headRefOid --jq .headRefOid 2>/dev/null || true)"
[[ "$head_sha" =~ ^[0-9a-f]{40}$ ]] || die "could not read the HEAD of PR #$pr ('$head_sha'): no verdict written, run again later."
sha_mark=" sha=$head_sha"
body="$( [ -n "$report" ] && cat "$report" || echo "(no report)")"
gh pr comment "$pr" -R "$FACTORY_REPO" --body "$(printf '<!-- factory:%s:%s%s -->\n### %s · %s\n\n%s\n' "$station" "$verdict" "$sha_mark" "$station" "$verdict" "$body")" >/dev/null
rounds="$(gh pr view "$pr" -R "$FACTORY_REPO" --json comments --jq '[.comments[].body|select(test("<!-- factory:[a-z]+:changes( sha=[0-9a-f]+)? -->"))]|length')"
case "$verdict" in
pass)
	case "$station" in
	review) next=qa ;;
	qa) next=approved ;;
	*) next=approved ;;
	esac
	set_stage pr "$pr" "$next"; [ -n "$issue" ] && set_stage issue "$issue" "$next" ;;
changes)
	if [ "$rounds" -gt "$FACTORY_MAX_ROUNDS" ]; then
		set_stage pr "$pr" needs-human; [ -n "$issue" ] && set_stage issue "$issue" needs-human; verdict="stuck"
	else
		set_stage pr "$pr" rework; [ -n "$issue" ] && set_stage issue "$issue" building
		# Sonnet gets one round to fix its own work; a second send-back moves it to Opus. (Before 30/11 it moved on the first:
		# 16/28 Sonnet PRs escalated, and Opus re-read from scratch for mistakes Sonnet could fix itself.)
		if [ -n "$issue" ] && [ "$rounds" -ge 2 ] && [ "$(lane_of pr "$pr")" = sonnet ]; then
			"$(dirname "$0")/escalate.sh" "$issue" "sent back by $station, round $rounds" "$pr" >/dev/null || true
		fi
	fi ;;
needs-human|noship)
	set_stage pr "$pr" needs-human; [ -n "$issue" ] && set_stage issue "$issue" needs-human ;;
needs-mouse)
	set_stage pr "$pr" needs-human; [ -n "$issue" ] && set_stage issue "$issue" needs-human
	label_add "$pr" qa:needs-mouse ;;
*) die "invalid verdict: $verdict" ;;
esac
# A QA verdict ends the QA run: release the mouse lock if that run still holds it for this PR.
[ "$station" != qa ] || "$(dirname "$0")/mouse.sh" release "$pr" >/dev/null 2>&1 || true
log_run "$station" "pr#$pr" "$verdict" "$rounds"
echo "PR=$pr STATION=$station VERDICT=$verdict ROUNDS=$rounds"
