#!/usr/bin/env bash
# Installs each line into a throwaway repo and runs every engine and line test there.
#   ./test.sh [line...]   (default: every line in lines/)
set -uo pipefail
here="$(cd "$(dirname "$0")" && pwd -P)"
lines=("$@"); [ ${#lines[@]} -gt 0 ] || for d in "$here"/lines/*/; do lines+=("$(basename "$d")"); done
fail=0
for line in "${lines[@]}"; do
	tmp="$(mktemp -d)"
	git -C "$tmp" init -q
	"$here/install.sh" --line "$line" "$tmp" >/dev/null || { echo "FAIL install $line"; fail=1; continue; }
	for t in "$tmp"/factory/tests/*-test.sh; do
		if bash "$t" >"$tmp/out" 2>&1; then echo "ok   $line/$(basename "$t")"
		else echo "FAIL $line/$(basename "$t")"; tail -5 "$tmp/out" | sed 's/^/     /'; fail=1; fi
	done
	rm -rf "$tmp"
done
exit "$fail"
