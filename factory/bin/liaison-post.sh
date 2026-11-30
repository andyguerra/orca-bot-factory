#!/usr/bin/env bash
# Jared posts the marketing update on the liaison issue, then moves the time mark.
. "$(dirname "$0")/lib.sh"
file="${1:?markdown file}"
[ -n "${FACTORY_LIAISON_ISSUE:-}" ] || die "FACTORY_LIAISON_ISSUE is not set in config.sh"
gh issue comment "$FACTORY_LIAISON_ISSUE" -R "$FACTORY_REPO" --body "$(printf '<!-- jared -->\n%s\n' "$(cat "$file")")" >/dev/null
now > "$STATE_DIR/jared-last"
log_run jared "issue#$FACTORY_LIAISON_ISSUE" posted
echo "POSTED issue#$FACTORY_LIAISON_ISSUE"
