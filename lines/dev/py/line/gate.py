"""gate: the machine gate (instead of CI). Scan for secrets, push the branch, run tools/dev/verify.sh, and write the commit
status `factory/checks` through the forge. Only this command writes that status.

The secret scan runs BEFORE the first push, so no Git object leaves the machine while in doubt; a scanner error also stops it.
Only masked facts are written (rule name, file, commit); never the matching line itself.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from factory import host, runlog
from factory.context import Context
from factory.errors import Die, Usage
from factory.ports import CheckState, Forge, Refused, Tracker

from . import worktree

VERIFY = "tools/dev/verify.sh"
KEEP_FAIL_LOGS = 20
# Git prints each file's own lines, whatever attributes, drivers and settings this machine's git config holds.
DIFF_OPTS = ("--text", "--no-color", "--no-ext-diff", "--no-textconv")
GITLEAKS_LOG_OPTS = (*DIFF_OPTS, "--root", "--diff-merges=first-parent")  # git 2.31 or newer
# The scan runs with the factory's own settings (GHSA-6mwg-55mf-873w): gitleaks' default rules, not the checkout's
# .gitleaks.toml, and neither inline allow comments nor a .gitleaksignore file, which the branch under scan controls
# (the last by scanning the git directory from a folder of the factory's, see _scan_with_gitleaks).
GITLEAKS_CONFIG = "[extend]\nuseDefault = true\n"
# For the second scan, which gives gitleaks the added lines without their paths: the generic rule also matches two public values
# of ordinary files, a go.sum checksum and a key fingerprint in Gradle's verification-metadata.xml (checked with gitleaks 8.30.1).
GITLEAKS_LINES_CONFIG = GITLEAKS_CONFIG + """
[[rules]]
id = "generic-api-key"
[[rules.allowlists]]
regexTarget = "match"
regexes = [''' v[0-9][0-9A-Za-z.+-]* h1:[0-9A-Za-z+/]{43}=\\s*$''', '''^trusted-key id="[0-9A-F]{40}"$''']
"""
# Gitleaks judges from the first chunk it reads (100,000 bytes in 8.30.1) whether its input is binary; blank lines fill that chunk.
GITLEAKS_LEAD = 100_000
# The fallback scan, for a machine without gitleaks: an added line that looks like a key, a token or a private key block.
SECRET = re.compile(rb"^\+.*((api[_-]?key|secret|token|password)[\"' ]*[:=] *[\"'][A-Za-z0-9_\-]{16,}|sk-[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY)",
	re.IGNORECASE | re.MULTILINE)


def find_gitleaks() -> str | None:
	return shutil.which("gitleaks")


def _git_bytes(repo: Path, *args: str) -> subprocess.CompletedProcess:
	return subprocess.run(["git", "-C", str(repo), *args], capture_output=True)


def _plain(text: str) -> str:
	"""A committed path may hold control characters or line separators (U+2028 and the like); they must not break a log line."""
	return "".join(ch if ch.isprintable() else "?" for ch in text)


class ScannerError(Exception):
	"""The scan could not be done; the message is safe to log."""


def _run_gitleaks(gitleaks: str, own: str, settings: str, fields: tuple[str, ...], *source: str, text: bytes | None = None) -> set[tuple]:
	"""These report fields of each secret gitleaks finds in `source` (its subcommand and arguments; `text` is its stdin), run in
	the factory's folder `own`."""
	config = Path(own) / "gitleaks.toml"
	config.write_text(settings, encoding="utf-8")
	# `--report-path -` writes the JSON report to stdout (checked with gitleaks 8.30.1, #66).
	try:
		r = subprocess.run([gitleaks, *source, f"--config={config}", "--ignore-gitleaks-allow", "--redact", "--report-format", "json",
			"--report-path", "-", "--no-banner"], cwd=own, input=text, capture_output=True)
	except OSError as e:
		raise ScannerError(f"could not run gitleaks ({type(e).__name__})") from e
	if r.returncode == 0:
		return set()
	if r.returncode != 1:
		raise ScannerError(f"gitleaks exited {r.returncode}")
	# Rule, file and commit come from the JSON report on stdout (stderr is never read), not from gitleaks' verbose text:
	# that text reprints committed lines, so a committed line could pose as a label. The report's own Match field is never logged.
	try:
		found = {tuple(f[k] for k in fields) for f in json.loads(r.stdout.decode("utf-8", "replace"))}
	except (ValueError, KeyError, TypeError):
		found = set()
	if not found:
		raise ScannerError("gitleaks printed no readable report")
	return found


def _added_lines(log: bytes) -> tuple[bytes, list[tuple[str, str]]]:
	"""The added lines of a `git log -p` made with --output-indicator-new=">" and `commit <sha>` headers, with a blank line before
	each hunk, and the (file, commit) each line of that text comes from."""
	lines, origin = [b""] * GITLEAKS_LEAD, [("", "")] * GITLEAKS_LEAD
	file = commit = ""
	for line in log.split(b"\n"):
		if line.startswith(b"commit "):
			commit = line[7:].decode()
		elif line.startswith(b"+++ "):
			file = line[4:].decode("utf-8", "replace").rstrip("\t").removeprefix("b/")
		elif line.startswith((b">", b"@@")):
			lines.append(line[1:] if line.startswith(b">") else b"")
			origin.append((file, commit))
	return b"\n".join(lines), origin


def _scan_with_gitleaks(repo: Path, span: str, gitleaks: str) -> list[tuple[str, str, str]]:
	"""The (rule, file, commit) of each secret gitleaks finds in the span's commits."""
	found_dir = _git_bytes(repo, "rev-parse", "--absolute-git-dir")
	if found_dir.returncode != 0:
		raise ScannerError("could not find the git directory")
	gitdir = Path(os.fsdecode(found_dir.stdout).strip())
	# Gitleaks always reads <source>/.gitleaksignore, and the source is the git directory.
	if os.path.lexists(gitdir / ".gitleaksignore"):
		raise ScannerError("the git directory holds a .gitleaksignore file; remove it")
	# Without --diff-merges, git log -p prints no diff for a merge, so gitleaks would never see what only a merge adds
	# (checked with gitleaks 8.30.1, #45). Gitleaks' own result says nothing if git refused these options, so the same
	# options first run on git itself, in the folder gitleaks is given: a refusal is a scanner error, never a pass (#65).
	log_opts = [*GITLEAKS_LOG_OPTS, span]
	log = _git_bytes(gitdir, "-c", "core.quotePath=false", "log", "-p", "-U0", "--output-indicator-new=>", "--dst-prefix=b/",
		"--format=commit %H", *log_opts)
	if log.returncode != 0:
		raise ScannerError("git does not accept the log options for gitleaks in the git directory (needs git 2.31 or newer, and a git directory git agrees to run in)")
	with tempfile.TemporaryDirectory(prefix="factory-gitleaks-") as own:
		# The source is the git directory and the working folder is the factory's: a source inside the checkout would read the
		# branch's .gitleaksignore (checked with gitleaks 8.30.1, GHSA-6mwg-55mf-873w).
		found = _run_gitleaks(gitleaks, own, GITLEAKS_CONFIG, ("RuleID", "File", "Commit"), "git", f"--log-opts={' '.join(log_opts)}", str(gitdir))
		# The same lines again without their paths, so that every file is scanned whatever its name.
		text, origin = _added_lines(log.stdout)
		in_lines = _run_gitleaks(gitleaks, own, GITLEAKS_LINES_CONFIG, ("RuleID", "StartLine"), "stdin", text=text)
	return sorted(found | {(rule, *origin[n - 1]) for rule, n in in_lines})


def scan_secrets(repo: Path, base: str, gitleaks: str | None) -> tuple[int, list[str]]:
	"""(0 clean | 1 secret found | 2 scanner error, the lines to log). The lines never hold a matched value."""
	lines = ["== secret scan (before push)"]
	if host.git(repo, "fetch", "-q", "origin", base).returncode != 0:
		return 2, [*lines, f"scanner error: could not fetch origin/{base}"]
	span = f"origin/{base}..HEAD"
	if gitleaks:
		try:
			found = _scan_with_gitleaks(repo, span, gitleaks)
		except ScannerError as e:
			return 2, [*lines, f"scanner error: {e}"]
		if not found:
			return 0, lines
		facts = [x for rule, file, commit in found for x in (f"RuleID:      {_plain(rule)}", f"File:        {_plain(file)}", f"Commit:      {_plain(commit)}")]
		return 1, [*lines, "secret found (value masked):", *facts]
	# Every commit (also a secret removed in a later commit) plus the combined diff with the base. A merge is shown as a
	# remerge diff (git 2.36+): what it changes against the automatic merge of its parents, so a secret only a merge adds
	# or a conflict fixed by hand is caught, while what either parent already holds is not replayed (an upstream merge,
	# #36; main merged into the branch, #42). Read as bytes: a line with a non-UTF-8 byte must not be dropped. Output
	# options are pinned so the user's git config cannot hide a line: --text prints a binary file's lines (else only
	# "Binary files differ"), --no-color keeps a colour escape from hiding the leading "+", --no-ext-diff stops an
	# external diff driver from changing what is printed, --no-textconv prints the file, not a textconv driver's
	# conversion of it, and --root prints a root commit's diff even with log.showRoot=false (an unrelated history merged
	# in). git prints no remerge diff for a merge of three or more parents, so those are also diffed against their first
	# parent; one that merges the base in replays the base's matches and fails closed.
	history = _git_bytes(repo, "log", "-p", *DIFF_OPTS, "--root", "--diff-merges=remerge", "--format=commit %h", span)
	octopus = _git_bytes(repo, "log", "-p", *DIFF_OPTS, "--min-parents=3", "--diff-merges=first-parent", "--format=commit %h", span)
	combined = _git_bytes(repo, "diff", *DIFF_OPTS, f"origin/{base}...HEAD")
	if any(r.returncode != 0 for r in (history, octopus, combined)):
		return 2, [*lines, "scanner error: git log/diff failed (the scan needs git 2.36 or newer)"]
	if any(SECRET.search(r.stdout) for r in (history, octopus, combined)):
		return 1, [*lines, "secret found (pattern match; content not recorded)"]
	return 0, lines


def keep_fail_log(ctx: Context, log: Path) -> Path:
	"""Copy a failed run's (masked) log to its own file named by SHA and failure time, so a rerun does not overwrite it. Keeps the newest 20."""
	kept = log.with_name(f"{log.stem}-fail-{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}.log")
	shutil.copyfile(log, kept)
	older = sorted(ctx.logs.glob("gate-*-fail-*.log"), key=lambda p: p.stat().st_mtime, reverse=True)[KEEP_FAIL_LOGS:]
	for p in older:
		p.unlink(missing_ok=True)
	return kept


def _tail(log: Path, n: int = 40) -> None:
	print("\n".join(log.read_text(encoding="utf-8", errors="replace").splitlines()[-n:]))


def _post(forge: Forge, sha: str, state: CheckState, description: str) -> None:
	try:
		forge.set_check(sha, state, description)
	except Refused as e:
		raise Die(f"could not write the gate status on {sha}: {e}") from e


def gate(ctx: Context, forge: Forge, repo: Path) -> int:
	"""Exit code of the gate: 0 pass, 1 fail. Prints `GATE=pass LOG=<log>` or `GATE=fail:<why> LOG=<log>` and, on failure, the log's tail."""
	base, branch = worktree.base(ctx), worktree.branch(repo)
	if branch == base:
		raise Die(f"do not run the gate on {base}: it is for a feature branch")
	if host.git(repo, "status", "--porcelain", "--untracked-files=no").stdout.strip():
		raise Die("uncommitted changes")
	sha = worktree.head(repo)
	log = ctx.logs / f"gate-{sha[:12]}.log"

	found, facts = scan_secrets(repo, base, find_gitleaks())
	log.write_text("\n".join(facts) + "\n", encoding="utf-8", newline="\n")
	if found:
		why = "secret" if found == 1 else "scanner"
		kept = keep_fail_log(ctx, log)
		runlog.append(ctx, "gate", sha, f"fail:{why}", "0", kept.as_posix())
		print(f"GATE=fail:{why} (not pushed) LOG={kept.as_posix()}")
		_tail(log)
		return 1

	pushed = host.git(repo, "push", "-q", "-u", "origin", branch)
	if pushed.returncode != 0:
		raise Die(f"could not push {branch}: {(pushed.stderr or pushed.stdout).strip()}")
	_post(forge, sha, CheckState.PENDING, "verify.sh running on the machine")
	with open(log, "ab") as out:
		out.write(f"== {VERIFY}\n".encode())
		out.flush()
		# One file for both streams, as the script wrote them, and growing while it runs.
		verify = subprocess.run([host.find_bash(), VERIFY], cwd=repo, stdout=out, stderr=subprocess.STDOUT)
	if verify.returncode == 0:
		_post(forge, sha, CheckState.SUCCESS, f"verify.sh green · log {log.name}")
		runlog.append(ctx, "gate", sha, "pass")
		print(f"GATE=pass LOG={log.as_posix()}")
		return 0
	kept = keep_fail_log(ctx, log)
	_post(forge, sha, CheckState.FAILURE, f"failed: verify · log {kept.name}")
	runlog.append(ctx, "gate", sha, "fail:verify", "0", kept.as_posix())
	print(f"GATE=fail:verify LOG={kept.as_posix()}")
	_tail(log)
	return 1


def run(ctx: Context, tracker: Tracker, forge: Forge, args: list[str]) -> int:
	if args:
		raise Usage("gate")
	return gate(ctx, forge, worktree.top())
