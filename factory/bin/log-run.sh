#!/usr/bin/env bash
# Appends one line to runs.jsonl (shared by every worktree, kept in git-common-dir, not committed).
. "$(dirname "$0")/lib.sh"
log_run "${1:?station}" "${2:?ref}" "${3:?result}" "${4:-0}" "${5:-}"
