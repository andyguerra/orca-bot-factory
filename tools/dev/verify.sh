#!/usr/bin/env bash
# The factory gate's check for this repo: ShellCheck every tracked shell script outside factory/ (any finding fails,
# since an unquoted $var is only a note), then the changelog file a factory change must add (#59), then the design checks
# of the Python code (design_checks.py, which needs the Ruff that setup_ruff.py installs) and their tests, then install every
# line fresh and run all its tests (test.sh), then check the verification map against stations.tsv (test_verify_map.py) and
# the verification tool's item step (test_verify_item.py), then the model of who holds a job (model/check.py, #251), then
# the Bot Factory plugin's tests, so a change to the engine cannot break the panel unnoticed.
cd "$(dirname "$0")/../.." || exit 1
command -v shellcheck >/dev/null || { echo "FAIL shellcheck not found: install it (scoop install shellcheck, brew install shellcheck or apt install shellcheck)"; exit 1; }
fail=0
if git ls-files -z -- '*.sh' engine/bin/factory install.sh test.sh ':(exclude)factory/*' | xargs -0 shellcheck; then echo "ok   shellcheck"
else echo "FAIL shellcheck"; fail=1; fi
python() { # the interpreter engine/bin/factory picks, in its order: on Windows python3 is the Microsoft Store stub
	if [ -n "${FACTORY_PYTHON:-}" ]; then "$FACTORY_PYTHON" -I "$@"; return; fi
	case "$OSTYPE" in
	msys* | cygwin*) if command -v py >/dev/null; then py -3 -I "$@"; else command python -I "$@"; fi ;;
	*) python3 -I "$@" ;;
	esac
}
if why="$(python lines/dev/py/line/changelog.py origin/main 2>&1)"; then echo "ok   changelog file"
else echo "FAIL changelog file: $why"; fail=1; fi
if out=$(python tools/dev/design_checks.py origin/main 2>&1); then echo "ok   design checks"
else echo "FAIL design checks"; echo "$out"; fail=1; fi
if out=$(python tools/dev/test_design_checks.py 2>&1); then echo "ok   design checks' tests"
else echo "FAIL design checks' tests"; echo "$out"; fail=1; fi
bash test.sh || fail=1
if out=$(python tools/dev/test_verify_map.py 2>&1); then echo "ok   verification map"
else echo "FAIL verification map"; echo "$out"; fail=1; fi
if out=$(python tools/dev/test_verify_item.py 2>&1); then echo "ok   verification tool's item step"
else echo "FAIL verification tool's item step"; echo "$out"; fail=1; fi
if out=$(python tools/dev/test_job_model.py 2>&1); then echo "ok   job model's own tests"
else echo "FAIL job model's own tests"; echo "$out"; fail=1; fi
if out=$(python tools/dev/model/check.py 2>&1); then echo "${out##*$'\n'}"
else echo "$out"; fail=1; fi
if [ -n "${CI:-}" ] && ! command -v "${ORCA:-orca}" >/dev/null; then echo "skip plugin tests: no Orca CLI on this CI runner"
elif "${ORCA:-orca}" plugin test .; then echo "ok   plugin tests"
else echo "FAIL plugin tests (orca plugin test)"; fail=1; fi
exit "$fail"
