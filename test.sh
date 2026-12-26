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
	if "$tmp/factory/bin/factory" test >"$tmp/out" 2>&1; then echo "ok   $line/python tests ($(grep -cE ' \.\.\. ok$' "$tmp/out") passed)"
	else echo "FAIL $line/python tests"
		# The failing tests' headers, then `factory test`'s summary line (#16); without one, the run crashed: show its tail.
		{ grep -E '^(FAIL|ERROR):' "$tmp/out" | head -20; grep -E '^factory test:' "$tmp/out" || tail -3 "$tmp/out"; } | sed 's/^/     /'
		fail=1; fi
	if [ -f "$here/lines/$line/issue-template.md" ]; then
		template="$tmp/.github/ISSUE_TEMPLATE/factory.md"
		if ! cmp -s "$here/lines/$line/issue-template.md" "$template"; then echo "FAIL $line/issue template: a fresh install lacks it"; fail=1
		elif echo mine >"$template"; "$here/install.sh" --line "$line" --force "$tmp" >/dev/null && [ "$(cat "$template")" = mine ]; then echo "ok   $line/issue template"
		else echo "FAIL $line/issue template: a second install changed the project's copy"; fail=1; fi
	fi
	# An update replaces the program's defaults and keeps the owner's config.sh.
	echo stale >"$tmp/factory/defaults/config.sh"; echo "# mine" >>"$tmp/factory/config.sh"
	if "$here/install.sh" --line "$line" "$tmp" >/dev/null && cmp -s "$here/lines/$line/config.sh" "$tmp/factory/defaults/config.sh" &&
		[ "$(tail -1 "$tmp/factory/config.sh")" = "# mine" ]; then echo "ok   $line/defaults"
	else echo "FAIL $line/defaults: an update must replace factory/defaults and keep factory/config.sh"; fail=1; fi
	rm -rf "$tmp"
done
exit "$fail"
