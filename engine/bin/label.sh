#!/usr/bin/env bash
# Adds/removes labels on an issue or PR (over REST, not `gh pr edit`): label.sh <number> +label -label ...
# Stage changes (factory:*) still go through stage.sh.
. "$(dirname "$0")/lib.sh"
n="${1:?number}"; shift
[ "$#" -gt 0 ] || die "usage: label.sh <number> +label -label ..."
add=(); rm=()
for a in "$@"; do
	case "$a" in
		+?*) add+=("${a#+}") ;;
		-?*) rm+=("${a#-}") ;;
		*) die "argument '$a' must start with + or -" ;;
	esac
done
[ "${#add[@]}" -eq 0 ] || label_add "$n" "${add[@]}" || die "could not add labels on #$n"
[ "${#rm[@]}" -eq 0 ] || label_rm "$n" "${rm[@]}" || die "could not remove labels on #$n"
