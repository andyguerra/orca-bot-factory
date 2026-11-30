#!/usr/bin/env bash
# Machine gate (instead of CI, GitHub Actions is out of quota): scan for secrets, push the branch, run tools/dev/verify.sh,
# writes the commit status "factory/checks" to GitHub. Only this script may write the status.
. "$(dirname "$0")/lib.sh"
cd "$(git rev-parse --show-toplevel)"
branch="$(git rev-parse --abbrev-ref HEAD)"
[ "$branch" != "$FACTORY_BASE" ] || die "do not run the gate on $FACTORY_BASE; use gate-main.sh"
[ -z "$(git status --porcelain --untracked-files=no)" ] || die "uncommitted changes"
sha="$(git rev-parse HEAD)"
log="$STATE_DIR/logs/gate-${sha:0:12}.log"
# Gate failed: copy the (masked) log to its own file named by SHA and failure time so a rerun does not overwrite it. Keeps the newest 20.
keep_fail_log() {
	local keep="${log%.log}-fail-$(date -u +%Y%m%dT%H%M%SZ).log"
	cp "$log" "$keep"
	ls -t "$STATE_DIR"/logs/gate-*-fail-*.log | tail -n +21 | xargs rm -f
	echo "$keep"
}
# Scan for secrets BEFORE the first push: no Git object leaves the machine while in doubt. A scanner error also stops.
# Only masked facts are written (count, rule name, file, commit); never the matching line itself.
scan_secrets() {
	echo "== secret scan (before push)"
	git fetch -q origin "$FACTORY_BASE" || { echo "scanner error: could not fetch origin/$FACTORY_BASE"; return 2; }
	local range="origin/$FACTORY_BASE..HEAD" out rc
	if command -v gitleaks >/dev/null; then
		out="$(gitleaks git --log-opts="$range" --redact --no-banner . 2>&1)"; rc=$?
		case $rc in
		0) return 0 ;;
		1) echo "secret found (value masked):"; printf '%s\n' "$out" | grep -E '^(RuleID|File|Commit):' || true; return 1 ;;
		*) echo "scanner error: gitleaks exited $rc"; return 2 ;;
		esac
	fi
	# Every commit (including secrets removed in a later commit) plus the combined diff with base: git log -p skips merge commit diffs without -m; LC_ALL=C so non-UTF-8 bytes do not make grep drop lines.
	# One grep reads the file directly: grep -q in a pipe sends SIGPIPE upstream, which pipefail reads as no match.
	trap 'rm -f "$log.scan"' EXIT
	{ git log -p -m --format='commit %h' "$range" && git diff "origin/$FACTORY_BASE...HEAD"; } >"$log.scan" 2>/dev/null || { rm -f "$log.scan"; echo "scanner error: git log/diff failed"; return 2; }
	if LC_ALL=C grep -q -a -E -i '^\+.*((api[_-]?key|secret|token|password)["'"'"' ]*[:=] *["'"'"'][A-Za-z0-9_\-]{16,}|sk-[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY)' "$log.scan"; then
		rm -f "$log.scan"; echo "secret found (pattern match; content not recorded)"; return 1
	fi
	rm -f "$log.scan"
}
scan_rc=0; scan_secrets >"$log" 2>&1 || scan_rc=$?
if [ "$scan_rc" -ne 0 ]; then
	reason=secret; [ "$scan_rc" -ne 1 ] && reason=scanner
	kept="$(keep_fail_log)"; log_run gate "$sha" "fail:$reason" 0 "$kept"; echo "GATE=fail:$reason (not pushed) LOG=$kept"; tail -40 "$log"; exit 1
fi
git push -q -u origin "$branch"
post() { gh api -X POST "repos/$FACTORY_REPO/statuses/$sha" -f state="$1" -f context="$FACTORY_STATUS_CONTEXT" -f description="$2" >/dev/null; }
post pending "verify.sh running on the machine"
fail=""
{
	echo "== tools/dev/verify.sh"
	./tools/dev/verify.sh || fail="verify"
} >>"$log" 2>&1
if [ -z "$fail" ]; then
	post success "verify.sh green (3 E2E) · log $(basename "$log")"; log_run gate "$sha" pass; echo "GATE=pass LOG=$log"
else
	kept="$(keep_fail_log)"; post failure "failed: $fail · log $(basename "$kept")"; log_run gate "$sha" "fail:$fail" 0 "$kept"; echo "GATE=fail:$fail LOG=$kept"; tail -40 "$log"; exit 1
fi
