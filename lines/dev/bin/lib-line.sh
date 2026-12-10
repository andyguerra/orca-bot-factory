#!/usr/bin/env bash
# Helpers of the dev line (issues → PRs → review → QA → ship), sourced by factory/bin/lib.sh. Not run on its own.
# Its commands are Python now (factory/py/line); the bash scripts left only need the state folders.
mkdir -p "$STATE_DIR/qa" "$STATE_DIR/digest"
