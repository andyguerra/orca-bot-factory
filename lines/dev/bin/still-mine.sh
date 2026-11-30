#!/usr/bin/env bash
# The review/qa stations call this before each heavy step (build, run-app, export, real use) and as soon as a run resumes
# after a pause: if the PR is still in the station's stage, exit 0 silently. If not, log `stale`, print why, exit 1.
# If labels cannot be read (gh signed out, no network), exit 2 without logging: an ordinary error, not stale.
# Usage: still-mine.sh <pr> <stage> <station>
. "$(dirname "$0")/lib.sh"
pr="${1:?pr}"; want="${2:?stage}"; station="${3:?station}"
cur="$(pr_stages "$pr")" || { echo "factory: could not read the stage of PR #$pr" >&2; exit 2; }
case ",$cur," in *",$want,"*) exit 0 ;; esac
log_run "$station" "pr#$pr" "stale" "" "PR is at '$cur', no longer $want (before a heavy step)"
die "PR #$pr is at '${cur:-no stage}', no longer $want: stopping this run, skipping the heavy step."
