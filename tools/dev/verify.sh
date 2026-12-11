#!/usr/bin/env bash
# The factory gate's check for this repo: install every line fresh and run all its tests (test.sh), then the
# Bot Factory plugin's tests, so a change to the engine cannot break the panel unnoticed.
here="$(cd "$(dirname "$0")/../.." && pwd -P)"
fail=0
bash "$here/test.sh" || fail=1
"${ORCA:-orca}" plugin test "$here" || { echo "FAIL plugin tests (orca plugin test)"; fail=1; }
exit "$fail"
