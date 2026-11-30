#!/usr/bin/env bash
# Tests ship.sh (and the SHA mark verdict.sh writes) with a fake gh: merges only the commit the deciding station approved,
# the merge is pinned to the SHA that passed the gate; if HEAD changes midway, no merge.
# Run when ship.sh or verdict.sh's verdict mark changes: bash factory/tests/ship-test.sh
set -uo pipefail
src="$(cd "$(dirname "$0")/.." && pwd -P)"
tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT
git init -q "$tmp/repo" && cp -R "$src" "$tmp/repo/factory"
bin="$tmp/repo/factory/bin"
export LOG="$tmp/calls.log" HEAD_FILE="$tmp/head" LABELS_FILE="$tmp/labels" COMMENTS_FILE="$tmp/comments"
fails=0
check() { if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "FAIL $1: expected '$2', got '$3'"; fails=$((fails+1)); fi; }
A="$(printf 'a%.0s' {1..40})" B="$(printf 'b%.0s' {1..40})" C="$(printf 'c%.0s' {1..40})"

# The fake gh keeps one PR's state (#7): HEAD_FILE, labels (one per line), comments (JSONL {body}).
# `pr view --json … --jq …` runs real jq on JSON built from that state, so ship.sh's verdict selector is really tested.
# GH_RACE=<sha>: right after the first HEAD read, HEAD changes to <sha>. GH_HEAD_FAIL=1: the HEAD read fails.
# Like the real one, `pr merge` only succeeds when --match-head-commit equals the current HEAD (without the flag it merges whatever HEAD is).
gh() {
	echo "$*" >>"$LOG"
	local q="" body="" a prev=""
	for a in "$@"; do case "$prev" in --jq) q="$a" ;; --body) body="$a" ;; esac; prev="$a"; done
	case "$1 ${2:-}" in
	"pr list") echo 7 ;;
	"pr view")
		case "$*" in *headRefOid*) [ -z "${GH_HEAD_FAIL:-}" ] || { echo "HTTP 502" >&2; return 1; } ;; esac
		jq -n --arg h "$(cat "$HEAD_FILE")" --slurpfile c "$COMMENTS_FILE" --rawfile l "$LABELS_FILE" \
			'{headRefOid:$h, comments:$c, labels:[$l|split("\n")[]|select(.!="")|{name:.}]}' | jq -r "$q"
		case "$*" in *headRefOid*) [ -z "${GH_RACE:-}" ] || { echo "$GH_RACE" >"$HEAD_FILE"; GH_RACE=; } ;; esac ;;
	"pr merge") local m=""; prev=""; for a in "$@"; do [ "$prev" = --match-head-commit ] && m="$a"; prev="$a"; done
		[ -z "$m" ] || [ "$m" = "$(cat "$HEAD_FILE")" ] ;;
	"pr comment") jq -Rsc '{body:.}' <<<"$body" >>"$COMMENTS_FILE" ;;
	"api repos/"*) case "$*" in
		*statuses*) echo success ;;
		*labels*) [ "$2" = "-X" ] || { jq -R '{name:.}' "$LABELS_FILE" | jq -s . | jq -r "$q"; } ;;
		esac ;;
	*) case "$1" in api) ;; *) echo "fake gh: unknown '$*'" >&2; return 1 ;; esac ;;
	esac
}
export -f gh

# reset <HEAD> [label…]: a fresh PR, no comments. comment <body>: adds one comment.
reset() { : >"$LOG"; : >"$COMMENTS_FILE"; echo "$1" >"$HEAD_FILE"; shift; printf '%s\n' factory:approved "$@" >"$LABELS_FILE"; }
comment() { jq -Rsc '{body:.}' <<<"$1" >>"$COMMENTS_FILE"; }
mark() { printf '<!-- factory:%s:%s%s -->\n### %s · %s\n\nreport\n' "$1" "$2" "${3:+ sha=$3}" "$1" "$2"; } # station verdict [sha]
ship() { out="$("$bin/ship.sh" 2>&1)"; grep '^PR=' <<<"$out"; }

reset "$A"; comment "$(mark review pass "$A")"; comment "$(mark qa pass "$A")"
check "(a) HEAD = SHA QA approved: merge" "PR=7 MERGED" "$(ship)"
check "merge always passes --match-head-commit with the checked SHA" 1 "$(grep -c "pr merge .*--match-head-commit $A" "$LOG")"

reset "$A"; comment "$(mark qa pass "$A")"
out="$(GH_RACE="$B" "$bin/ship.sh" 2>&1)"
check "HEAD changes midway: no merge" "PR=7 BLOCKED head changed" "$(grep '^PR=' <<<"$out")"
check "...moves the PR to review to check the new HEAD" 1 "$(grep -c 'labels\[\]=factory:review' "$LOG")"
check "...and not to needs-human" 0 "$(grep -c 'labels\[\]=factory:needs-human' "$LOG")"
check "...with exactly one comment naming both SHAs" 1 "$(grep '^pr comment 7 ' "$LOG" | grep "${A:0:12}" | grep -c "${B:0:12}")"

reset "$B"; comment "$(mark qa pass "$A")"
check "(b) new HEAD after approval, gate green: no merge" "PR=7 BLOCKED head not approved" "$(ship)"
check "...pr merge not called" 0 "$(grep -c '^pr merge' "$LOG")"
check "...back to review, not needs-human" "1 0" "$(grep -c 'labels\[\]=factory:review' "$LOG") $(grep -c 'labels\[\]=factory:needs-human' "$LOG")"
check "...comment names both SHAs, the approved SHA printed once as 12 characters" "1 1" \
	"$(grep -c "${B:0:12}" <<<"$(tail -n1 "$COMMENTS_FILE")") $(grep -oE 'a{12,}' <<<"$(tail -n1 "$COMMENTS_FILE")" | grep -cx 'a\{12\}')"
check "...no changes mark written" 0 "$(grep -c 'factory:[a-z]*:changes' "$LOG")"

reset "$C" qa:skip; comment "$(mark review pass "$C")"
check "(c) qa:skip PR: SHA from review pass, merge when it equals HEAD" "PR=7 MERGED" "$(ship)"

reset "$C"; comment "$(mark review pass "$C")"
check "(c) ordinary PR with only a review pass at HEAD: no merge (QA decides)" "PR=7 BLOCKED head not approved" "$(ship)"

reset "$B"; comment "$(mark qa pass "$A")"; comment "$(mark review pass "$B")"
check "(c) review pass on a new HEAD after an old QA pass: no merge" "PR=7 BLOCKED head not approved" "$(ship)"

reset "$A"; comment "$(mark qa pass)"
check "(d) old verdict without sha=: no merge" "PR=7 BLOCKED head not approved" "$(ship)"
check "...back to review" 1 "$(grep -c 'labels\[\]=factory:review' "$LOG")"

reset "$A"; comment "$(mark qa pass "$A")"; comment "$(mark qa pass)"
check "last QA pass without sha=: no fallback to an earlier pass's SHA" "PR=7 BLOCKED head not approved" "$(ship)"

reset "$A"; comment "$(printf 'quoting:\n%s' "$(mark qa pass "$A")")"
check "a mark inside another comment: does not count" "PR=7 BLOCKED head not approved" "$(ship)"

# A clean main merge after approval keeps the verdict. Real repo: base M0 → PR commit P (approved) → main moves to M1 → merge M1 into the PR.
g() { git -C "$tmp/repo" -c user.name=t -c user.email=t@t "$@"; }
g checkout -q -b main 2>/dev/null; echo 0 >"$tmp/repo/a.txt"; g add a.txt; g commit -qm M0
g checkout -q -b pr; echo p >"$tmp/repo/p.txt"; g add p.txt; g commit -qm P; P="$(g rev-parse HEAD)"
g checkout -q main; echo 1 >"$tmp/repo/m.txt"; g add m.txt; g commit -qm M1; g update-ref refs/remotes/origin/main main
g checkout -q pr; g merge -q --no-ff -m "merge main" main; MG="$(g rev-parse HEAD)"
reset "$MG"; comment "$(mark qa pass "$P")"
check "(e) HEAD = approved + clean main merge: merge, no re-review" "PR=7 MERGED" "$(ship)"
check "...merges exactly the new HEAD" 1 "$(grep -c "pr merge .*--match-head-commit $MG" "$LOG")"
check "...not sent back to review" 0 "$(grep -c 'labels\[\]=factory:review' "$LOG")"
echo x >>"$tmp/repo/p.txt"; g commit -qam "extra edit after merge"; X="$(g rev-parse HEAD)"
reset "$X"; comment "$(mark qa pass "$P")"
check "(e) a plain commit after approval: needs re-review" "PR=7 BLOCKED head not approved" "$(ship)"
g reset -q --hard "$MG"; echo evil >>"$tmp/repo/p.txt"; g commit -qa --amend -m "merge main (hand edit)"; EV="$(g rev-parse HEAD)"
reset "$EV"; comment "$(mark qa pass "$P")"
check "(e) hand-edited merge: needs re-review" "PR=7 BLOCKED head not approved" "$(ship)"
g checkout -q -b side main; echo s >"$tmp/repo/s.txt"; g add s.txt; g commit -qm "other branch"; g checkout -q pr; g reset -q --hard "$P"
g merge -q --no-ff -m "merge other branch" side; SD="$(g rev-parse HEAD)"
reset "$SD"; comment "$(mark qa pass "$P")"
check "(e) merging a branch that is not main: needs re-review" "PR=7 BLOCKED head not approved" "$(ship)"

# verdict.sh → ship.sh: the mark verdict.sh writes can be read back.
reset "$A" factory:qa; : >"$LABELS_FILE"; echo factory:qa >"$LABELS_FILE"
out="$("$bin/verdict.sh" 7 qa pass 2>&1)"; check "K1 verdict.sh writes the verdict" 0 "$?"
check "K1 mark opens the comment with sha=<HEAD>" "<!-- factory:qa:pass sha=$A -->" "$(jq -r .body "$COMMENTS_FILE" | head -n1)"
echo factory:approved >"$LABELS_FILE"; : >"$LOG"
check "K1 ship.sh accepts verdict.sh's mark: merge" "PR=7 MERGED" "$(ship)"

reset "$A"; echo factory:qa >"$LABELS_FILE"
out="$(GH_HEAD_FAIL=1 "$bin/verdict.sh" 7 qa pass 2>&1)"; check "K1 HEAD read fails: verdict.sh exits with an error" 1 "$?"
check "...no comment written" 0 "$(wc -l <"$COMMENTS_FILE" | tr -d ' ')"
check "...stage unchanged" 0 "$(grep -c 'labels\[\]=' "$LOG")"

[ "$fails" -eq 0 ] && echo "PASS" || { echo "$fails failed"; exit 1; }
