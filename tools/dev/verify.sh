#!/usr/bin/env bash
# The factory gate's check for this repo: ShellCheck every tracked shell script outside factory/ (any finding fails,
# since an unquoted $var is only a note), then the changelog file a factory change must add (#59), then the design checks
# of the Python code (design_checks.py, which needs the Ruff and mypy that setup_ruff.py and setup_mypy.py install) and their tests, then install every
# line fresh, run all its tests and check that the bots' instructions name only commands and files that exist (test.sh,
# #282), then check the verification map against stations.tsv (test_verify_map.py) and test the instructions check itself,
# then that the nine souls share one section and name no script we lack (test_souls.py),
# then the model of who holds a job (model/check.py, #251), then the Bot Factory plugin's tests, so a change to the engine
# cannot break the panel unnoticed.
cd "$(dirname "$0")/../.." || exit 1
command -v shellcheck >/dev/null || { echo "FAIL shellcheck not found: install it (scoop install shellcheck, brew install shellcheck or apt install shellcheck)"; exit 1; }
fail=0
if git ls-files -z -- '*.sh' engine/bin/factory install.sh test.sh ':(exclude)factory/*' | xargs -0 shellcheck; then echo "ok   shellcheck"
else echo "FAIL shellcheck"; fail=1; fi
. tools/dev/python.sh
if why="$(python lines/dev/py/line/changelog.py origin/main 2>&1)"; then echo "ok   changelog file"
else echo "FAIL changelog file: $why"; fail=1; fi
if out=$(python tools/dev/design_checks.py origin/main 2>&1); then echo "ok   design checks"
else echo "FAIL design checks"; echo "$out"; fail=1; fi
if out=$(python tools/dev/test_design_checks.py 2>&1); then echo "ok   design checks' tests"
else echo "FAIL design checks' tests"; echo "$out"; fail=1; fi
bash test.sh || fail=1
if out=$(python tools/dev/test_verify_map.py 2>&1); then echo "ok   verification map"
else echo "FAIL verification map"; echo "$out"; fail=1; fi
if out=$(python tools/dev/test_check_instructions.py 2>&1); then echo "ok   tests of the instructions check"
else echo "FAIL tests of the instructions check"; echo "$out"; fail=1; fi
if out=$(python tools/dev/test_souls.py 2>&1); then echo "ok   souls"
else echo "FAIL souls"; echo "$out"; fail=1; fi
if out=$(python tools/dev/test_job_model.py 2>&1); then echo "ok   job model's own tests"
else echo "FAIL job model's own tests"; echo "$out"; fail=1; fi
if out=$(python tools/dev/model/check.py 2>&1); then echo "${out##*$'\n'}"
else echo "$out"; fail=1; fi
if [ -n "${CI:-}" ] && ! command -v "${ORCA:-orca}" >/dev/null; then echo "skip plugin tests: no Orca CLI on this CI runner"
elif "${ORCA:-orca}" plugin test .; then echo "ok   plugin tests"
else echo "FAIL plugin tests (orca plugin test)"; fail=1; fi
exit "$fail"
