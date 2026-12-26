# shellcheck shell=bash
# Sourced by verify.sh and test.sh.
python() { # the interpreter engine/bin/factory picks, in its order: on Windows python3 is the Microsoft Store stub
	if [ -n "${FACTORY_PYTHON:-}" ]; then "$FACTORY_PYTHON" -I "$@"; return; fi
	case "$OSTYPE" in
	msys* | cygwin*) if command -v py >/dev/null; then py -3 -I "$@"; else command python -I "$@"; fi ;;
	*) python3 -I "$@" ;;
	esac
}
