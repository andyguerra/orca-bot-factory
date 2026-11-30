#!/usr/bin/env bash
# Tests gate.sh's secret scan: it must run BEFORE the push, stop on a scanner error or a found secret,
# and never leak the marker into stdout/stderr/log. Uses a temp Git remote, a fake gh, a fake marker.
# Run when gate.sh changes: bash factory/tests/gate-scan-test.sh
set -uo pipefail
src="$(cd "$(dirname "$0")/.." && pwd -P)"
tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT
marker="sk-$(printf 'Q%.0s' {1..24})"   # built at run time so this file holds no fake secret itself
fails=0
check() { if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "FAIL $1: expected '$2', got '$3'"; fails=$((fails+1)); fi; }
gh() { return 0; }; export -f gh

git init -q --bare "$tmp/remote.git"
git clone -q "$tmp/remote.git" "$tmp/repo" 2>/dev/null
cd "$tmp/repo" && git config user.email t@t && git config user.name t && git checkout -q -b main
cp -R "$src" factory; mkdir -p tools/dev; printf '#!/bin/sh\nexit 0\n' >tools/dev/verify.sh; chmod +x tools/dev/verify.sh
git add -A && git commit -qm base && git push -q origin main
git checkout -q -b factory/test
echo "token = \"$marker\"" >leak.txt; git add leak.txt; git commit -qm leak
fakebin="$tmp/fakebin"; mkdir -p "$fakebin"
run() { # name -> run the gate, collect stdout+stderr in $tmp/out
	PATH="$fakebin:$PATH" bash factory/bin/gate.sh >"$tmp/out" 2>&1; echo $?; }
remote_has() { git --git-dir="$tmp/remote.git" rev-parse -q --verify refs/heads/factory/test >/dev/null && echo yes || echo no; }
clean_check() { # name
	check "$1: no marker in stdout/stderr" 0 "$(grep -c "$marker" "$tmp/out")"
	check "$1: no marker in the log" 0 "$(cat "$tmp"/repo/.git/factory/logs/gate-*.log 2>/dev/null | grep -c "$marker")"
	check "$1: remote untouched" no "$(remote_has)"; }

# 1. Fallback path (no gitleaks), secret found.
check "fallback finds secret: gate fails" 1 "$(run)"; clean_check "fallback/secret"
# 2. Fallback path, scanner error (cannot fetch origin).
git remote set-url origin "$tmp/missing.git"
check "fallback scanner error: gate fails" 1 "$(run)"; clean_check "fallback/error"
git remote set-url origin "$tmp/remote.git"
# 3. Fake gitleaks: secret found (code 1, prints the marker if anything leaks).
printf '#!/bin/sh\necho "RuleID:      generic"\necho "File:        leak.txt"\necho "Line: token = %s"\nexit 1\n' "$marker" >"$fakebin/gitleaks"; chmod +x "$fakebin/gitleaks"
check "gitleaks finds secret: gate fails" 1 "$(run)"; clean_check "gitleaks/secret"
# 4. Fake gitleaks: error (code 2, prints the marker to stderr).
printf '#!/bin/sh\necho "boom %s" >&2\nexit 2\n' "$marker" >"$fakebin/gitleaks"
check "gitleaks error: gate fails" 1 "$(run)"; clean_check "gitleaks/error"
rm "$fakebin/gitleaks"
# 5. Fallback: marker on the first line, then over 64 KB of added lines (grep -q in a pipe once missed it through SIGPIPE).
{ echo "token = \"$marker\""; for i in $(seq 2000); do echo "added line number $i, long enough to overflow the pipe buffer"; done; } >big.txt
git add big.txt; git commit -qm big
check "fallback, large diff: gate fails" 1 "$(run)"; clean_check "fallback/large diff"
git --git-dir="$tmp/remote.git" update-ref -d refs/heads/factory/test 2>/dev/null; git reset -q --hard HEAD~2
# 6. Fallback: the marker only lives in a merge commit (git log -p skips merge diffs by default).
git checkout -q -b side main; echo side >side.txt; git add side.txt; git commit -qm side
git checkout -q factory/test; git merge -q --no-ff --no-commit side >/dev/null 2>&1
echo "token = \"$marker\"" >evil.txt; git add evil.txt; git commit -qm merge
check "fallback, merge commit: gate fails" 1 "$(run)"; clean_check "fallback/merge"
git --git-dir="$tmp/remote.git" update-ref -d refs/heads/factory/test 2>/dev/null; git reset -q --hard main
# 6b. Fallback: marker added in a merge commit, removed in a later commit (the combined diff with base no longer shows it; needs git log -p -m).
git checkout -q -b side2 main; echo side2 >side2.txt; git add side2.txt; git commit -qm side2
git checkout -q factory/test; git merge -q --no-ff --no-commit side2 >/dev/null 2>&1
echo "token = \"$marker\"" >evil2.txt; git add evil2.txt; git commit -qm merge2
git rm -q evil2.txt; git commit -qm remove
check "fallback, merge then removed: gate fails" 1 "$(run)"; clean_check "fallback/merge-removed"
git --git-dir="$tmp/remote.git" update-ref -d refs/heads/factory/test 2>/dev/null; git reset -q --hard main
# 6c. Fallback: marker after a non-UTF-8 byte on the same line (grep in a UTF-8 locale drops the line).
{ printf '\377'; echo "token = \"$marker\""; } >bin.txt; git add bin.txt; git commit -qm bin
check "fallback, non-UTF-8 byte: gate fails" 1 "$(LC_ALL=en_US.UTF-8 run)"; clean_check "fallback/odd byte"
git --git-dir="$tmp/remote.git" update-ref -d refs/heads/factory/test 2>/dev/null; git reset -q --hard main
# 7. Clean: push and pass the gate.
check "clean branch: gate passes" 0 "$(run)"
check "clean branch: remote has the branch" yes "$(remote_has)"
[ "$fails" -eq 0 ] && echo "all passed" || { echo "$fails failed"; exit 1; }
