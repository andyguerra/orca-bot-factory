#!/usr/bin/env bash
# The factory gate's check for this repo: ShellCheck every tracked shell script outside factory/ (any finding fails,
# since an unquoted $var is only a note), then the changelog file a factory change must add (#59), then install every
# line fresh and run all its tests (test.sh), then the Bot Factory plugin's tests, so a change to the engine cannot break
# the panel unnoticed.
cd "$(dirname "$0")/../.." || exit 1
command -v shellcheck >/dev/null || { echo "FAIL shellcheck not found: install it (scoop install shellcheck, brew install shellcheck or apt install shellcheck)"; exit 1; }
fail=0
if git ls-files -z -- '*.sh' engine/bin/factory install.sh test.sh ':(exclude)factory/*' | xargs -0 shellcheck; then echo "ok   shellcheck"
else echo "FAIL shellcheck"; fail=1; fi
case "$OSTYPE" in msys* | cygwin*) py=(py -3); command -v py >/dev/null || py=(python) ;; *) py=(python3) ;; esac  # as engine/bin/factory
[ -z "${FACTORY_PYTHON:-}" ] || py=("$FACTORY_PYTHON")
if why="$("${py[@]}" -I lines/dev/py/line/changelog.py origin/main 2>&1)"; then echo "ok   changelog file"
else echo "FAIL changelog file: $why"; fail=1; fi
bash test.sh || fail=1
if [ -n "${CI:-}" ] && ! command -v "${ORCA:-orca}" >/dev/null; then echo "skip plugin tests: no Orca CLI on this CI runner"
elif "${ORCA:-orca}" plugin test .; then echo "ok   plugin tests"
else echo "FAIL plugin tests (orca plugin test)"; fail=1; fi
exit "$fail"
