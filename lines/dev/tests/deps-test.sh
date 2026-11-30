#!/usr/bin/env bash
# Tests deps_open and ready_issues (lib.sh) with a fake gh. Run when dependency handling in claim.sh/has-work.sh changes: bash factory/tests/deps-test.sh
set -uo pipefail
src="$(cd "$(dirname "$0")/.." && pwd -P)"
tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT
git init -q "$tmp/repo" && cp -R "$src" "$tmp/repo/factory"
fails=0
check() { if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "FAIL $1: expected '$2', got '$3'"; fails=$((fails+1)); fi; }
# Fake issues: 1 no dependency; 2 depends on closed #10; 3 depends on #10, #11 (11 open); 4 upper-case legacy PHỤ THUỘC #11; 5 mentions #11 on another line; 11 open, 10 closed
body() { case "$1" in
	1) printf 'Nothing here' ;;
	2) printf 'x\n**Depends on: #10 (merge first).**\n' ;;
	3) printf '**Depends on: #10, #11 (merge first).**\n' ;;
	4) printf 'PHỤ THUỘC #11\n' ;;
	5) printf 'See #11 for more\n' ;;
	6) printf 'Phụ thuộc: #6, #10\n' ;;
	7) echo 'HTTP 503' >&2; return 1 ;;
	8) printf 'Depends on: #10, #12\n' ;;
	9) printf 'Depends on: #13\n' ;;
	esac; }
# 12: state read fails (503); 13: merged PR
state() { case "$1" in 11) echo OPEN ;; 12) echo 'HTTP 503' >&2; return 1 ;; 13) echo MERGED ;; *) echo CLOSED ;; esac; }
. "$tmp/repo/factory/bin/lib.sh"
gh() {
	case "$1 $2" in
	"issue view") case "$*" in *"--json body"*) body "$3" ;; *"--json state"*) state "$3" ;; esac ;;
	"issue list") printf '9\n3\n1\n' ;;
	esac
}
check "K4 no dependency line" "" "$(deps_open 1)"
check "K1 dependency closed" "" "$(deps_open 2)"
check "K2 one dependency still open" "11" "$(deps_open 3)"
check "upper case" "11" "$(deps_open 4)"
check "#N on another line is ignored" "" "$(deps_open 5)"
check "self-reference does not count" "" "$(deps_open 6)"
rc=0; deps_open 7 >/dev/null 2>&1 || rc=$?; check "body unreadable → error" 1 "$rc"
rc=0; deps_open 8 >/dev/null 2>&1 || rc=$?; check "state unreadable → error" 1 "$rc"
check "merged PR counts as done" "" "$(deps_open 9)"
check "ready_issues" "9 3 1" "$(ready_issues sonnet | tr '\n' ' ' | sed 's/ $//')"
[ "$fails" -eq 0 ] || { echo "$fails failed"; exit 1; }
echo "all ok"
