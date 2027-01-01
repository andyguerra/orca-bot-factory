#!/usr/bin/env bash
# Verifies this checkout's factory the way a bot uses it: a fresh install, then the commands a station runs, against real Orca
# where that is safe and a fake GitHub for everything that writes to GitHub.
#   .claude/skills/verify/verify.sh [--dry-run] [step...]
# Steps, in order (default: install start cleanup station item): install start cleanup station item notify
# Every step but item needs this checkout's install, so install runs first whenever one of them is named.
#   install  fresh install.sh into the scratch repo, the owner's settings it wrote, stations check, commit and push to its own bare origin
#   start    factory start verify: a real Orca workspace of the scratch repo (registered once in Orca, hidden)
#   cleanup  factory cleanup <that workspace>: gone from disk and from Orca
#   station  has-work, claim, next-pr, still-mine and stage over a fake GitHub, in-process (station.py)
#   item     orca bot item add + cancel on a throwaway item (only inside a bot's chat; skipped elsewhere)
#   notify   factory notify: a real toast with sound, so only when asked for
# --dry-run prints what the Orca and toast steps would do, and does them not. Evidence: $FACTORY_VERIFY_HOME/runs/<id>/.
# One run at a time per FACTORY_VERIFY_HOME: a second run waits for none, it fails at once.
set -uo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
src="$(cd "$here/../../.." && pwd -P)"    # the checkout under test
native() { if command -v cygpath >/dev/null; then cygpath -m "$1"; else printf '%s\n' "$1"; fi; }
home="$(native "${FACTORY_VERIFY_HOME:-${TMPDIR:-/tmp}/factory-verify}")"
scratch="$home/scratch"                   # Orca has no command to forget a project: each FACTORY_VERIFY_HOME registers one more
out="$home/runs/$(date +%Y%m%dT%H%M%S)"
orca="${ORCA:-orca}"
# Nothing here may write to GitHub as the owner: every token is a dummy, and the install's FACTORY_REPO names no real repo.
export GH_TOKEN=factory-verify-not-a-token GITHUB_TOKEN=factory-verify-not-a-token
export FACTORY_HOME="$home/owner"

order=(install start cleanup station item notify)   # the order steps always run in, whatever order they were named in
dry=0; steps=()
for a in "$@"; do
	case "$a" in
	--dry-run) dry=1 ;;
	-h | --help) sed -n '2,14p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
	-*) echo "verify: unknown flag: $a (run with --help)" >&2; exit 2 ;;
	*) case " ${order[*]} " in *" $a "*) steps+=("$a") ;; *) echo "verify: unknown step: $a (run with --help)" >&2; exit 2 ;; esac ;;
	esac
done
[ ${#steps[@]} -gt 0 ] || steps=(install start cleanup station item)
case " ${steps[*]} " in *" install "*) ;; *" start "* | *" cleanup "* | *" station "* | *" notify "*) steps=(install "${steps[@]}") ;; esac
mkdir -p "$home/runs"
if ! mkdir "$home/lock" 2>/dev/null; then
	echo "FAIL verify: another run holds $home/lock"; echo "     next: wait for it to finish; if no verify run is going, remove that folder"; exit 1
fi
trap 'rmdir "$home/lock"' EXIT
mkdir -p "$out"
failed=(); step=""

fail() { # fail <what went wrong> <what to do next>
	echo "FAIL $step: $1"; echo "     next: $2"; failed+=("$step"); return 1
}
log() { # log <command...>: run it, keep command, stdout, stderr and exit code in $out/<step>.log; stdout to ours
	local rc
	{ echo "\$ $*"; } >>"$out/$step.log"
	"$@" >"$out/$step.out" 2>"$out/$step.err"; rc=$?
	{ cat "$out/$step.out"; sed 's/^/stderr: /' "$out/$step.err"; echo "exit $rc"; } >>"$out/$step.log"
	cat "$out/$step.out"; return "$rc"
}
factory() { log "$scratch/factory/bin/factory" "$@"; }
would() { echo "dry-run $step: would $*"; }
python() { # the interpreter engine/bin/factory picks, in its order: on Windows python3 is the Microsoft Store stub
	if [ -n "${FACTORY_PYTHON:-}" ]; then "$FACTORY_PYTHON" -I "$@"; return; fi
	case "$OSTYPE" in
	msys* | cygwin*) if command -v py >/dev/null; then py -3 -I "$@"; else command python -I "$@"; fi ;;
	*) python3 -I "$@" ;;
	esac
}

empty() { find "$1" -mindepth 1 ! -path "$1/.git" -delete; }   # all but <dir>/.git itself, which Windows can refuse to move or delete (#210)

step_install() {
	# A workspace a failed run left behind would hold factory/ files open on Windows; remove it before wiping. Read from .git's
	# own files: git lists nothing in a damaged repo. A stale record can name a folder that is no longer ours.
	local f wt back left=()
	for f in "$scratch"/.git/worktrees/*/gitdir; do
		read -r wt 2>/dev/null <"$f" || continue
		read -r back 2>/dev/null <"$wt" || continue
		wt="${wt%/.git}"; back="${back#gitdir: }"
		[ "${back%/.git/worktrees/*}" -ef "$scratch" ] || continue
		if [ "$dry" = 1 ]; then fail "a failed run left the workspace $wt" "run verify.sh without --dry-run, which removes it"; return; fi
		"$orca" worktree rm --worktree "path:$wt" --force --json >/dev/null 2>&1 || { empty "$wt" && rm "$wt/.git"; } 2>>"$out/install.log"
		[ ! -e "$wt/.git" ] || { fail "could not remove the workspace $wt a failed run left (see $out/install.log)" "close what holds files open there, or delete it, and run again"; return; }
		left+=("$wt")
	done
	# Both repos start afresh: a clean-up of the Temp folder can take any of their files.
	# install.sh reads the repository's name from the remote; git itself goes to the bare origin beside the scratch repo.
	{ mkdir -p "$scratch/.git" "$scratch.git" && empty "$scratch" && empty "$scratch.git" &&
		git init -q --bare -b main "$scratch.git" && git init -q -b main "$scratch" &&
		git -C "$scratch" remote add origin https://github.com/factory-verify/no-such-repo.git &&
		git -C "$scratch" config "url.$scratch.git.insteadOf" https://github.com/factory-verify/no-such-repo.git; } 2>>"$out/install.log" ||
		{ fail "could not start $scratch and $scratch.git afresh (see $out/install.log)" "close what holds files open there, or delete both and run again"; return; }
	rm -rf "$FACTORY_HOME"   # the last run's: this folder is the tool's own, under $home
	log "$src/install.sh" --line dev "$scratch" >/dev/null ||
		{ fail "install.sh --line dev failed (see $out/install.log)" "run $src/install.sh --line dev $scratch by hand and fix what it prints"; return; }
	[ -x "$scratch/factory/bin/factory" ] && [ -f "$scratch/factory/bin/factory.cmd" ] && [ -f "$scratch/factory/RUN.md" ] ||
		{ fail "the install has no factory/bin/factory, factory.cmd or RUN.md" "check install.sh's copy list against engine/"; return; }
	factory >/dev/null; { [ $? = 2 ] && grep -q '^  start <station>' "$out/install.err"; } ||
		{ fail "factory with no command did not print its usage and exit 2 (see $out/install.log)" "run $scratch/factory/bin/factory and read the error"; return; }
	local entry="$FACTORY_HOME/projects/scratch"
	if [ "$(cat "$entry/path")" != "$scratch" ] || ! grep -q '^FACTORY_REPO="factory-verify/no-such-repo"' "$entry/config.sh"; then
		fail "install.sh did not write the owner's settings with the scratch repo's addresses to $entry" "read engine/py/factory/settings_init.py"; return
	fi
	factory stations check "$entry/stations.tsv" >/dev/null ||
		{ fail "the station table install.sh wrote does not pass stations check (see $out/install.log)" "fix lines/dev/stations.tsv or settings_init.py _table"; return; }
	echo 'FACTORY_QA_BATCH_SIZE=4' >>"$scratch/.factory/config.sh"
	{ git -C "$scratch" -c core.autocrlf=false add -A && git -C "$scratch" -c user.name=verify -c user.email=verify@localhost commit -q --allow-empty -m "verify $out" &&
		git -C "$scratch" push -q origin main; } ||
		{ fail "could not commit and push the install to the scratch origin" "run git -C $scratch status and fix it, or delete $home"; return; }
	# Seen on Windows: after a damaged repo, the emptied workspace folder itself stays busy until the repo is whole again.
	for wt in ${left[@]+"${left[@]}"}; do
		[ ! -d "$wt" ] || rmdir "$wt" 2>>"$out/install.log" || echo "note install: the empty folder $wt is still there; delete it by hand"
	done
	if ! factory settings >"$out/settings" || grep -qE '^(Unknown|Ignored|Left over)' "$out/settings" || ! grep -qE '^FACTORY_QA_BATCH_SIZE +4 .*\[project ' "$out/settings"; then
		fail "factory settings does not read the new install's settings cleanly (see $out/settings and install.log)" "read engine/py/factory/config.py"; return
	fi
	echo "ok   install ($(git -C "$scratch" ls-files factory | wc -l) files under factory/)"
}

step_start() {
	if [ "$dry" = 1 ]; then
		would "register $scratch in Orca once (orca repo add, repo hide), then factory start verify"; return
	fi
	# Orca makes workspaces only for a registered project; a hidden one keeps working for every command that names it
	# (github.com/stablyai/orca docs/site/content/docs/cli/reference.mdx, `repo hide`).
	if ! "$orca" repo show --repo "path:$scratch" --json >/dev/null 2>&1; then
		{ log "$orca" repo add --path "$scratch" --json >/dev/null && log "$orca" repo hide --repo "path:$scratch" --json >/dev/null; } ||
			{ fail "could not register $scratch in Orca (see $out/start.log)" "is Orca running? try: $orca repo add --path $scratch"; return; }
	fi
	factory start verify >"$out/start.brief"
	local rc=$? wt
	wt="$(sed -n '1s/^WORKTREE=//p' "$out/start.brief")"
	[ "$rc" = 0 ] || { fail "factory start exited $rc: $(tail -1 "$out/start.err")" "read $out/start.log; the error names what Orca or git refused"; return; }
	[ -n "$wt" ] || { fail "factory start printed no WORKTREE= line first (see $out/start.brief)" "read engine/py/factory/workspace.py start()"; return; }
	echo "$wt" >"$out/worktree"
	[ -d "$wt/factory" ] || { fail "factory start printed WORKTREE=$wt but no workspace with factory/ is there" "read engine/py/factory/workspace.py start()"; return; }
	# Orca shows any git worktree of a registered project, so knowing it is no proof Orca made it. Only orca worktree create
	# records the comment workspace.py start() passes ("<station> run"); a plain git worktree has an empty one.
	"$orca" worktree show --worktree "path:$wt" --json >"$out/start.show" 2>&1; cat "$out/start.show" >>"$out/start.log"
	grep -q '"comment": *"verify run[" ]' "$out/start.show" ||
		{ fail "Orca's record of $wt has no comment starting with \"verify run\", which factory start gives orca worktree create (see $out/start.show)" "the workspace must come from orca worktree create; read engine/py/factory/workspace.py start()"; return; }
	grep -q '^===== factory/RUN.md' "$out/start.brief" ||
		{ fail "factory start printed no brief after WORKTREE= (see $out/start.brief)" "read engine/py/factory/brief.py"; return; }
	echo "ok   start (Orca workspace $wt)"
}

step_cleanup() {
	if [ "$dry" = 1 ]; then would "factory cleanup <the workspace start made>"; return; fi
	local wt; wt="$(cat "$out/worktree" 2>/dev/null)"
	if [ -z "$wt" ]; then
		case " ${failed[*]} " in
		*" start "*) fail "no workspace to remove: the start step failed" "fix the start failure above first" ;;
		*) fail "no workspace from the start step in this run" "run: verify.sh start cleanup" ;;
		esac; return
	fi
	(cd "$home" && factory cleanup "$wt") >/dev/null ||
		{ fail "factory cleanup $wt failed (see $out/cleanup.log)" "the log names why the workspace was kept"; return; }
	[ ! -e "$wt" ] || { fail "factory cleanup left $wt on disk" "read engine/py/factory/cleanup.py _remove_worktree"; return; }
	! "$orca" worktree show --worktree "path:$wt" --json >/dev/null 2>&1 ||
		{ fail "Orca still lists $wt after factory cleanup" "run $orca worktree rm --worktree path:$wt --force, then read cleanup.py"; return; }
	echo "ok   cleanup (workspace gone from disk and Orca)"
}

step_station() {
	log python "$here/station.py" "$scratch/factory" ||
		{ local rc=$? why; why="$(sed -n 's/^FAIL //p' "$out/station.out" | head -1)"; why="${why:-station.py exited $rc: $(tail -1 "$out/station.err")}"
		  fail "$why" "read $out/station.log; it shows each command's output over the fake GitHub"; return; }
	echo "ok   station ($(grep -c '^ok' "$out/station.out") commands over a fake GitHub)"
}

step_item() {
	if [ "$dry" = 1 ]; then would "orca bot item add a throwaway item, then cancel it"; return; fi
	# Only a bot writes items, from its own chat; elsewhere Orca refuses with "Run this from the bot's chat."
	# (github.com/stablyai/orca src/main/runtime/rpc/methods/bots-items-write-support.ts).
	log "$orca" bot item add --title 'factory verify: throwaway item' --done-means 'cancelled by verify.sh' --json >/dev/null
	local rc=$? n
	if [ "$rc" != 0 ] && grep -qF "Run this from the bot's chat." "$out/item.out" "$out/item.err"; then
		echo "skip item (not inside a bot's chat: $(grep -hF "from the bot's chat" "$out/item.out" "$out/item.err" | head -1))"; return
	fi
	n="$(grep -oE '"number": *[0-9]+' "$out/item.out" | head -1 | grep -oE '[0-9]+$')"
	[ "$rc" = 0 ] && [ -n "$n" ] || { fail "orca bot item add failed (see $out/item.log)" "run $orca bot item add --help and compare"; return; }
	log "$orca" bot item cancel "$n" --reason 'factory verify throwaway' --json >/dev/null ||
		{ fail "could not cancel the throwaway item $n (see $out/item.log)" "cancel it by hand: $orca bot item cancel $n --reason verify"; return; }
	echo "ok   item (added and cancelled item $n)"
}

step_notify() {
	if [ "$dry" = 1 ]; then would "factory notify: a toast titled 'Factory verify'"; return; fi
	factory notify "Factory verify" "verify.sh notify step: this toast is expected" >/dev/null ||
		{ fail "factory notify exited non-zero, which it never should (see $out/notify.log)" "read engine/py/factory/notify.py"; return; }
	echo "ok   notify (look for the 'Factory verify' toast; notify never fails, so the toast is the proof)"
}

t0=$SECONDS
for step in "${order[@]}"; do
	case " ${steps[*]} " in *" $step "*) ;; *) continue ;; esac
	"step_$step" && continue
	if [ "$step" = install ]; then echo "verify: install failed, so no later step ran: they would test an older install"; break; fi
done
echo "verify: ${#steps[@]} steps in $((SECONDS - t0))s; evidence in $out"
if [ ${#failed[@]} -gt 0 ]; then echo "verify: ${#failed[@]} failed: ${failed[*]}"; exit 1; fi
