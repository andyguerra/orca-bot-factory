#!/usr/bin/env bash
# Tests bot-cleanup.sh: removes old+clean+pushed worktrees; keeps old+dirty, old+unpushed HEAD, young, and the running run's worktree.
# A locked worktree (cannot be removed): logged to errors.log, non-zero exit, bot-workspace.sh still makes a new workspace.
# Run when bot-cleanup.sh changes: bash factory/tests/cleanup-test.sh
set -uo pipefail
src="$(cd "$(dirname "$0")/.." && pwd -P)"
tmp="$(cd "$(mktemp -d)" && pwd -P)"; trap 'rm -rf "$tmp"' EXIT
fails=0
check() { if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "FAIL $1: expected '$2', got '$3'"; fails=$((fails+1)); fi; }
exists() { [ -d "$1" ] && echo kept || echo gone; }

git init -q --bare "$tmp/remote.git"
git clone -q "$tmp/remote.git" "$tmp/repo" 2>/dev/null
cd "$tmp/repo" && git config user.email t@t && git config user.name t && git checkout -q -b main
cp -R "$src" factory; git add -A && git commit -qm base && git push -q origin main
wt="$tmp/repo-wt"; mkdir -p "$wt"
for n in oldclean olddirty oldunpushed young current; do git worktree add -q --detach "$wt/bot-$n" main; done
echo x >"$wt/bot-olddirty/f.txt"
(cd "$wt/bot-oldunpushed" && git commit -q --allow-empty -m local)
old="$(date -v-5H +%Y%m%d%H%M 2>/dev/null || date -d '5 hours ago' +%Y%m%d%H%M)"
for n in oldclean olddirty oldunpushed current; do touch -t "$old" "$wt/bot-$n"; done

(cd "$wt/bot-current" && FACTORY_CLEANUP_MAIN="$tmp/repo" bash "$tmp/repo/factory/bin/bot-cleanup.sh" >/dev/null 2>&1); rc=$?
check "finishes" 0 "$rc"
check "old+clean+pushed: removed" gone "$(exists "$wt/bot-oldclean")"
check "old+dirty: kept" kept "$(exists "$wt/bot-olddirty")"
check "old+unpushed HEAD: kept" kept "$(exists "$wt/bot-oldunpushed")"
check "young: kept" kept "$(exists "$wt/bot-young")"
check "running run's worktree: kept" kept "$(exists "$wt/bot-current")"

# End of run: remove the finished worktree at once even if young; a dirty worktree stays but loses target/.
echo /target >>"$tmp/repo/.git/info/exclude"   # like the real repo's .gitignore
for n in donenow donedirty; do git worktree add -q --detach "$wt/bot-$n" main; mkdir -p "$wt/bot-$n/target"; echo b >"$wt/bot-$n/target/big"; done
echo x >"$wt/bot-donedirty/f.txt"
(cd "$tmp" && FACTORY_CLEANUP_MAIN="$tmp/repo" bash "$tmp/repo/factory/bin/bot-cleanup.sh" "$wt/bot-donenow" "$wt/bot-donedirty" "$tmp" >/dev/null 2>&1); rc=$?
check "end of run: finishes" 0 "$rc"
check "end of run: clean+pushed (young): removed" gone "$(exists "$wt/bot-donenow")"
check "end of run: dirty: kept" kept "$(exists "$wt/bot-donedirty")"
check "end of run: dirty: target/ removed" gone "$(exists "$wt/bot-donedirty/target")"
check "end of run: path outside bot-*: untouched" kept "$(exists "$tmp")"

# An old, clean, pushed but locked worktree: git refuses to remove it; it must log and fail, not stay silent.
log="$tmp/repo/.git/factory/logs/errors.log"; rm -f "$log"
git worktree add -q --detach "$wt/bot-locked" main && git worktree lock "$wt/bot-locked"
touch -t "$old" "$wt/bot-locked"
(cd "$tmp" && FACTORY_CLEANUP_MAIN="$tmp/repo" bash "$tmp/repo/factory/bin/bot-cleanup.sh" >/dev/null 2>&1); rc=$?
check "locked: non-zero exit" 1 "$rc"
check "locked: kept" kept "$(exists "$wt/bot-locked")"
check "locked: errors.log names the worktree" 1 "$(grep -c "could not remove $wt/bot-locked" "$log" 2>/dev/null || echo 0)"

# bot-workspace.sh still makes a new workspace when cleanup fails, and stdout is only the path.
echo "FACTORY_MAIN_CHECKOUT=\"$tmp/repo\"" >>"$tmp/repo/factory/config.sh"
out="$(cd "$tmp" && bash "$tmp/repo/factory/bin/bot-workspace.sh" test 2>/dev/null)"; rc=$?
check "workspace: finishes" 0 "$rc"
check "workspace: created" kept "$(exists "$out")"
check "workspace: errors.log has the bot-workspace.sh line" 1 "$(grep -c "bot-workspace.sh: bot-cleanup.sh failed" "$log" 2>/dev/null || echo 0)"
shared="$tmp/repo-wt/.targets/test"
check "workspace: target is a symlink to the station's shared build" "$shared" "$(readlink "$out/target")"
check "workspace: the target symlink does not dirty the worktree" "" "$(git -C "$out" status --porcelain)"
echo b >"$shared/big"
git worktree unlock "$wt/bot-locked"
(cd "$tmp" && FACTORY_CLEANUP_MAIN="$tmp/repo" bash "$tmp/repo/factory/bin/bot-cleanup.sh" "$out" >/dev/null 2>&1)
check "workspace: end-of-run cleanup removes the worktree" gone "$(exists "$out")"
check "workspace: end-of-run cleanup keeps the shared build" 1 "$(ls "$shared" | grep -c big)"
# Shared build over the cap: a new run wipes it (no cargo holds its lock).
echo "FACTORY_TARGET_MAX_GB=0" >>"$tmp/repo/factory/config.sh"
out2="$(cd "$tmp" && bash "$tmp/repo/factory/bin/bot-workspace.sh" test 2>/dev/null)"
check "workspace: shared build over the cap is wiped" 0 "$(ls -A "$shared" | wc -l | tr -d ' ')"
check "workspace: the new worktree still has the target symlink" "$shared" "$(readlink "$out2/target")"
[ "$fails" -eq 0 ] || { echo "$fails failed"; exit 1; }
echo "all ok"
