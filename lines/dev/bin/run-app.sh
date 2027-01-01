#!/usr/bin/env bash
# Runs the project's app from the current worktree with its own QA folder, never touching the owner's installed app.
# The command is FACTORY_RUN_APP in config.sh. It runs at the worktree's top folder with FACTORY_QA_DIR set and TMPDIR
# inside it; the command passes them to the app's own settings.
. "$(dirname "$0")/lib.sh"
[ -n "${FACTORY_RUN_APP:-}" ] || die "FACTORY_RUN_APP is empty: set the command that starts the app in .factory/config.sh"
tag="${1:-qa}"
qa="$STATE_DIR/qa/$tag"; mkdir -p "$qa/data" "$qa/tmp" "$qa/shots"
export FACTORY_QA_DIR="$qa" TMPDIR="$qa/tmp/"
echo "QA_DIR=$qa SHOTS=$qa/shots"
cd "$(git rev-parse --show-toplevel)" && exec bash -c "$FACTORY_RUN_APP"
