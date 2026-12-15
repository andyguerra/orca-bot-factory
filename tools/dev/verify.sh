#!/usr/bin/env bash
# The factory gate's check for this repo: ShellCheck every tracked shell script outside factory/ (any finding fails,
# since an unquoted $var is only a note), then install every line fresh and run all its tests (test.sh), then the
# Bot Factory plugin's tests, so a change to the engine cannot break the panel unnoticed.
cd "$(dirname "$0")/../.." || exit 1
command -v shellcheck >/dev/null || { echo "FAIL shellcheck not found: install it (scoop install shellcheck, brew install shellcheck or apt install shellcheck)"; exit 1; }
fail=0
if git ls-files -z -- '*.sh' engine/bin/factory install.sh test.sh ':(exclude)factory/*' | xargs -0 shellcheck; then echo "ok   shellcheck"
else echo "FAIL shellcheck"; fail=1; fi
bash test.sh || fail=1
py=python3; command -v py >/dev/null && py="py -3"
# shellcheck disable=SC2086
if $py -I tools/dev/test_verify_map.py >/dev/null 2>&1; then echo "ok   verification map"
else echo "FAIL verification map"; $py -I tools/dev/test_verify_map.py 2>&1 | tail -5; fail=1; fi
if [ -n "${CI:-}" ] && ! command -v "${ORCA:-orca}" >/dev/null; then echo "skip plugin tests: no Orca CLI on this CI runner"
elif "${ORCA:-orca}" plugin test .; then echo "ok   plugin tests"
else echo "FAIL plugin tests (orca plugin test)"; fail=1; fi
exit "$fail"
