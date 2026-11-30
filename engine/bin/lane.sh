#!/usr/bin/env bash
# Precheck that picks the model along a fallback chain: lane.sh <chain> <this station's model> [precheck command...]
#   chain: models in order of preference, e.g. fable,codex,opus. The station runs when every model before it is out of limit
#   and its own model is not (the last model in the chain always runs when due). Then runs the precheck command, if any.
# The old form still works: lane.sh codex|fallback [command...] = chain codex,opus.
here="$(dirname "$0")"
case "${1:-}" in
codex) set -- codex,opus codex "${@:2}" ;;
fallback) set -- codex,opus opus "${@:2}" ;;
esac
chain="${1:?chain, e.g. fable,codex,opus}"; mine="${2:?model of this station}"; shift 2
limited() { case "$1" in codex) "$here/codex-limited.sh" ;; fable) "$here/fable-limited.sh" ;; *) return 1 ;; esac; }
IFS=, read -r -a models <<<"$chain"; last="${models[${#models[@]}-1]}"
found=0
for m in "${models[@]}"; do
	if [ "$m" = "$mine" ]; then
		found=1
		[ "$m" = "$last" ] || ! limited "$m" || exit 1
		break
	fi
	limited "$m" || exit 1 # an earlier model is still usable: not this station's turn
done
[ "$found" = 1 ] || exit 2
[ "$#" -gt 0 ] || exit 0
exec "$@"
