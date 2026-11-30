#!/usr/bin/env bash
# Jared's precheck: a newly merged PR, new marketing feedback, or a new comment on the liaison issue.
# Exit code: 0 work to do, 1 no work (nothing in errors.log), 2 feed broken (logged to errors.log by the ERR trap).
. "$(dirname "$0")/lib.sh"
f="$("$(dirname "$0")/liaison-feed.sh")"
# `; true`: a jq failure is still logged by the trap, but n stays empty so the comparison below returns 2 as before.
n="$(echo "$f" | jq '(.shipped|length) + (.marketing_feedback_issues|length) + (.marketing_comments_on_liaison_issue|length)'; true)"
[ "$n" = 0 ] && exit 1
[ "$n" -gt 0 ]
