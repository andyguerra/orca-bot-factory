#!/usr/bin/env bash
# Prints the oldest PR number at stage <stage> (filtered by size if given); exit 1 if none. The precheck for Reviewer/QA/Shipper.
. "$(dirname "$0")/lib.sh"
stage="${1:?stage}"; size="${2:-}"   # size: S | M | (empty = every PR)
case "$size" in
S) f='[.[] | select(any(.labels[]; .name=="size:S"))]' ;;
M) f='[.[] | select(all(.labels[]; .name!="size:S"))]' ;;
"") f='.' ;;
*) die "size must be S or M" ;;
esac
# QA: a PR the owner just lent the mouse to goes first, but only once it passed review (see MOUSE_READY in lib.sh).
n=""
[ "$stage" = qa ] && n="$(gh pr list -R "$FACTORY_REPO" --state open --label qa:mouse-ok --json number,labels --jq "[.[] | select($MOUSE_READY)] | $f | sort_by(.number)[0].number // empty")"
[ -n "$n" ] || n="$(gh pr list -R "$FACTORY_REPO" --state open --label "factory:$stage" --json number,labels --jq "$f | sort_by(.number)[0].number // empty")"
[ -n "$n" ] || exit 1
echo "$n"
