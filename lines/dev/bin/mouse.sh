#!/usr/bin/env bash
# The real mouse for QA: each time the owner agrees (label `qa:mouse-ok`), only one run may use it.
#   mouse.sh claim <pr>    exit 0: this run holds the mouse and removed the label; exit 1: no mouse for this run.
#   mouse.sh release <pr>  give the mouse back when done (even if the run fails midway). verdict.sh … qa also releases it.
#   mouse.sh status        who holds the mouse, and since when.
# The lock is a folder in $STATE: mkdir is atomic, so of two overlapping runs only one gets the lock. The run with the lock
# removes the label with one DELETE; it gets the mouse only when GitHub confirms the removal (the label was there and is now gone), so one
# approval cannot be reused. The lock never expires by itself: a QA run can be long, and there is no sure way to know it has
# stopped. The lock is released only by the run holding it, when QA gives that PR a verdict, or by the owner by hand (`release <pr>`).
. "$(dirname "$0")/lib.sh"
cmd="${1:?claim|release|status}"; pr="${2:-}"
lock="$STATE_DIR/mouse.lock"

case "$cmd" in
claim)
	[ -n "$pr" ] || die "missing PR number"
	if ! mkdir "$lock" 2>/dev/null; then
		owner="$(cat "$lock/owner" 2>/dev/null || echo '?')"
		die "another run holds the mouse ($owner); this run does the background part only. If that run has fully stopped, release the lock with: factory/bin/mouse.sh release ${owner%% *}"
	fi
	echo "pr#$pr $(now)" > "$lock/owner"
	ok="$(gh pr view "$pr" -R "$FACTORY_REPO" --json state,labels --jq "(.state==\"OPEN\") and $MOUSE_READY")" || ok=false
	if [ "$ok" != true ]; then
		rm -rf "$lock"
		die "PR #$pr has no mouse loan (no qa:mouse-ok, another run already used the label, or the PR has not passed review)"
	fi
	# No read-then-delete: DELETE fails (404) when the label is gone, and a network/API error is also a failure.
	if ! gh api -X DELETE "repos/$FACTORY_REPO/issues/$pr/labels/$(jq -rn '"qa:mouse-ok"|@uri')" >/dev/null 2>&1; then
		rm -rf "$lock"
		die "could not confirm removing qa:mouse-ok on PR #$pr (label withdrawn or GitHub error); this run will not use the mouse"
	fi
	log_run qa-mouse "pr#$pr" claimed
	echo "MOUSE=pr#$pr" ;;
release)
	[ -n "$pr" ] || die "missing PR number"
	pr="${pr#pr#}"
	[ -d "$lock" ] || exit 0
	owner="$(cat "$lock/owner" 2>/dev/null || true)"
	[ "${owner%% *}" = "pr#$pr" ] || die "the mouse lock belongs to ${owner:-?}, not PR #$pr"
	rm -rf "$lock"
	log_run qa-mouse "pr#$pr" released ;;
status)
	if [ -d "$lock" ]; then echo "held: $(cat "$lock/owner" 2>/dev/null || echo '?')"; else echo "free"; fi ;;
*) die "invalid command: $cmd" ;;
esac
