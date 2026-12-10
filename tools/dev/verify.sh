#!/usr/bin/env bash
# The factory gate's check for this repo: install every line fresh and run all its tests (test.sh).
exec bash "$(dirname "$0")/../../test.sh"
