#!/usr/bin/env bash
# Tests run-app.sh: it runs the project's app command from the worktree's top folder, with its own QA folder.
# Run when it changes: bash factory/tests/run-app-test.sh
set -uo pipefail
src="$(cd "$(dirname "$0")/.." && pwd -P)"
tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT
repo="$tmp/repo"; git init -q "$repo" && cp -R "$src" "$repo/factory" && rm -f "$repo/factory/project.env"
state="$(git -C "$repo" rev-parse --path-format=absolute --git-common-dir)/factory"
gh() { :; }; export -f gh
# A main branch without the factory, as before an install is committed: the settings are the checkout's own.
git -C "$repo" update-ref refs/remotes/origin/main "$(git -C "$repo" -c user.name=t -c user.email=t@t commit-tree -m base "$(git -C "$repo" mktree </dev/null)")"
export FACTORY_HOME="$tmp/home"
fails=0
check() { if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "FAIL $1: expected '$2', got '$3'"; fails=$((fails+1)); fi; }

# A fake app that prints what it was started with.
mkdir -p "$repo/tools/dev" "$repo/sub"
cat >"$repo/tools/dev/run-desktop.sh" <<'SH'
#!/usr/bin/env bash
echo "PWD=$(pwd -P)"; echo "TMPDIR=$TMPDIR"; echo "DATA=$TOBI_DATA_DIR"; echo "FULL=$TOBI_SUPERVISOR_START_FULL"
SH
chmod +x "$repo/tools/dev/run-desktop.sh"
printf 'FACTORY_REPO="acme/app"\nFACTORY_OWNER="acme"\nFACTORY_BASE="main"\nFACTORY_MAIN_CHECKOUT="%s"\n' "$repo" >>"$repo/factory/config.sh"
cat >>"$repo/factory/config.sh" <<'CFG'
FACTORY_RUN_APP='TOBI_DATA_DIR="$FACTORY_QA_DIR/data" TOBI_SUPERVISOR_START_FULL=1 ./tools/dev/run-desktop.sh'
CFG

# K1: started from a subfolder, the app runs at the top folder with the QA folder's data and temp folders.
out="$(cd "$repo/sub" && "$repo/factory/bin/run-app.sh" qa-7 2>&1)"; check "K1 exits 0" 0 "$?"
qa="$state/qa/qa-7"
check "K1 prints the QA folder" "QA_DIR=$qa SHOTS=$qa/shots" "$(sed -n 1p <<<"$out")"
check "K1 runs at the top folder" "PWD=$(cd "$repo" && pwd -P)" "$(grep '^PWD=' <<<"$out")"
check "K1 TMPDIR is the QA temp folder" "TMPDIR=$qa/tmp/" "$(grep '^TMPDIR=' <<<"$out")"
check "K1 the project gets its data folder" "DATA=$qa/data" "$(grep '^DATA=' <<<"$out")"
check "K1 the project's own variables pass" "FULL=1" "$(grep '^FULL=' <<<"$out")"
check "K1 makes data, tmp and shots" "data shots tmp" "$(ls "$qa" | tr '\n' ' ' | sed 's/ $//')"

# K2: no app command in config.sh → fail with what to set, start nothing.
echo 'FACTORY_RUN_APP=""' >>"$repo/factory/config.sh"
out="$(cd "$repo" && "$repo/factory/bin/run-app.sh" qa-8 2>&1)"; check "K2 exits 1" 1 "$?"
case "$out" in *"FACTORY_RUN_APP is empty"*) ok=yes ;; *) ok=no ;; esac; check "K2 says what to set" yes "$ok"
check "K2 starts nothing" "" "$(grep '^PWD=' <<<"$out")"

[ "$fails" -eq 0 ] || { echo "$fails failed"; exit 1; }
echo "PASS"
