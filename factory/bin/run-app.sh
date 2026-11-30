#!/usr/bin/env bash
# QA: runs Puff from the current worktree with its own data and socket, never touching the owner's real Puff.
. "$(dirname "$0")/lib.sh"
tag="${1:-qa}"
qa="$STATE_DIR/qa/$tag"; mkdir -p "$qa/data" "$qa/tmp" "$qa/shots"
export TMPDIR="$qa/tmp/" TOBI_DATA_DIR="$qa/data" TOBI_SUPERVISOR_START_FULL=1
echo "QA_DIR=$qa SHOTS=$qa/shots"
cd "$(git rev-parse --show-toplevel)" && exec ./tools/dev/run-desktop.sh
