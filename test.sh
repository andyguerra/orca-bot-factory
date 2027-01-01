#!/usr/bin/env bash
# Installs each line into a throwaway repo and runs every engine and line test there; the dev line's install also shows
# whether the bots' instructions name only commands and files that exist (tools/dev/check_instructions.py).
#   ./test.sh [line...]   (default: every line in lines/)
set -uo pipefail
here="$(cd "$(dirname "$0")" && pwd -P)"
. "$here/tools/dev/python.sh"
lines=("$@"); [ ${#lines[@]} -gt 0 ] || for d in "$here"/lines/*/; do lines+=("$(basename "$d")"); done
fail=0
for line in "${lines[@]}"; do
	tmp="$(mktemp -d)"
	export FACTORY_HOME="$tmp/home"   # install.sh writes the owner's settings there, never to the real folder
	git -C "$tmp" init -q && git -C "$tmp" remote add origin https://github.com/acme/app.git
	git -C "$tmp" update-ref refs/remotes/origin/main "$(git -C "$tmp" -c user.name=t -c user.email=t@t commit-tree -m base "$(git -C "$tmp" mktree </dev/null)")"
	"$here/install.sh" --line "$line" "$tmp" >/dev/null || { echo "FAIL install $line"; fail=1; continue; }
	if [ "$line" = dev ]; then
		if out="$(python "$here/tools/dev/check_instructions.py" "$tmp" 2>&1)"; then echo "ok   bots' instructions ($out)"
		else echo "FAIL bots' instructions (a name that is right although it is not here: EXCEPTIONS in tools/dev/check_instructions.py)"; echo "$out"; fail=1; fi
	fi
	for t in "$tmp"/factory/tests/*-test.sh; do
		if bash "$t" >"$tmp/out" 2>&1; then echo "ok   $line/$(basename "$t")"
		else echo "FAIL $line/$(basename "$t")"; tail -5 "$tmp/out" | sed 's/^/     /'; fail=1; fi
	done
	if FACTORY_SOURCE="$here" "$tmp/factory/bin/factory" test >"$tmp/out" 2>&1; then echo "ok   $line/python tests ($(grep -cE ' \.\.\. ok$' "$tmp/out") passed)"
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
	entry=("$FACTORY_HOME"/projects/*/)
	if [ -z "$(cd "$tmp/factory" && ls -d config.sh stations.tsv project.env roles 2>/dev/null)" ] && [ -f "$tmp/.factory/config.sh" ] &&
		shown="$("$tmp/factory/bin/factory" settings)" && ! grep -qE '^(Unknown|Ignored|Left over)' <<<"$shown" &&
		grep -qE '^FACTORY_REPO +acme/app  \[pc ' <<<"$shown" && [ ${#entry[@]} = 1 ]; then echo "ok   $line/new project"
	else echo "FAIL $line/new project: the program goes in factory/, the owner's settings on the PC, the project's in .factory/, and factory settings reads them"; fail=1; fi
	echo stale >"$tmp/factory/defaults/config.sh"; echo "# mine" | tee -a "$tmp/.factory/config.sh" >>"${entry[0]}config.sh"
	if "$here/install.sh" --line "$line" --force "$tmp" >/dev/null && cmp -s "$here/lines/$line/config.sh" "$tmp/factory/defaults/config.sh" &&
		[ "$(tail -qn1 "$tmp/.factory/config.sh" "${entry[0]}config.sh")" = $'# mine\n# mine' ]; then echo "ok   $line/defaults"
	else echo "FAIL $line/defaults: an update must replace factory/defaults and keep the project's and the owner's settings"; fail=1; fi
	# A project that still has the old files: an update leaves them alone, also with --force, and writes no entry.
	rm -rf "$FACTORY_HOME" "$tmp/.factory"; mkdir "$tmp/factory/roles"
	for name in config.sh stations.tsv project.env roles/qa.md; do echo "# mine" >"$tmp/factory/$name"; done
	if "$here/install.sh" --line "$line" --force "$tmp" >"$tmp/out" && grep -q 'docs/INSTALL.md' "$tmp/out" && [ ! -e "$FACTORY_HOME" ] && [ ! -e "$tmp/.factory" ] &&
		[ "$(cd "$tmp/factory" && cat config.sh stations.tsv project.env roles/*)" = "$(printf '# mine\n%.0s' 1 2 3 4)" ]; then echo "ok   $line/old files"
	else echo "FAIL $line/old files: an update must leave them alone and say how to move"; fail=1; fi
	rm -rf "$tmp"
done
exit "$fail"
