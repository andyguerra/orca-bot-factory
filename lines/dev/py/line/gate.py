"""gate: the machine gate (instead of CI). Scan for secrets, push the branch, run tools/dev/verify.sh, and write the commit
status `factory/checks` through the forge. Only this command writes that status.

The secret scan runs BEFORE the first push, so no Git object leaves the machine while in doubt; a scanner error also stops it.
It runs only the pinned gitleaks that `factory setup-gitleaks` installs (line/gitleaks.py); without it the gate stops (#78).
Only masked facts are written (rule name, file, commit); never the matching line itself.
"""
from __future__ import annotations

import contextlib
import json
import os
import shutil
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from factory import host, runlog
from factory.context import Context
from factory.errors import Die, Usage
from factory.ports import CheckState, Forge, Refused, Tracker

from . import decoded, gitleaks, worktree

VERIFY = "tools/dev/verify.sh"
KEEP_FAIL_LOGS = 20
# Git prints each file's own lines and whole path whatever attributes, drivers and settings this machine's git config holds.
GITLEAKS_LOG_OPTS = ("--text", "--no-color", "--no-ext-diff", "--no-textconv", "--src-prefix=a/", "--dst-prefix=b/",
	*decoded.HISTORY)
# The scan runs with the factory's own settings (GHSA-6mwg-55mf-873w): the pinned gitleaks' default rules without their lists of
# skipped paths, so no file is skipped for its name alone; not the checkout's .gitleaks.toml, and neither inline allow comments
# nor a .gitleaksignore file, which the branch under scan controls (the last by scanning the git directory from a folder of the
# factory's, see run_gitleaks).
GITLEAKS_DEFAULTS = Path(__file__).with_name(f"gitleaks-{gitleaks.VERSION}.toml")
# Public values of ordinary files that the default rules match, now that those files are scanned (checked with gitleaks 8.30.1):
# a go.sum or go.work.sum checksum, a key id in Gradle's verification metadata, a locked version in gradle.lockfile, the example
# tokens in @octokit/auth-token's README, and the line of the settings file that defines a rule.
# Gitleaks gives a "line" target with the line break before it, hence the leading \s*; the [t] and [0] keep this file from matching.
# Each one pins the whole line, or only the match, so that a key elsewhere on the line is still found.
GITLEAKS_EXEMPT = """
[[rules]]
id = "aws-amazon-bedrock-api-key-short-lived"
[[rules.allowlists]]
condition = "AND"
paths = ['''(?:^|/)gitleaks-[0-9.]+\\.toml$''']
regexTarget = "line"
regexes = ['''^\\s*regex = '{3}bedrock-api-key-YmVkcm9jay5hbWF6b25hd3MuY29[t]'{3}\\s*$''']
[[rules]]
id = "generic-api-key"
[[rules.allowlists]]
condition = "AND"
paths = ['''(?:^|/)go\\.(?:work\\.)?sum$''']
regexTarget = "line"
regexes = ['''^\\s*[A-Za-z0-9._~/!+-]+ v[0-9][0-9A-Za-z.+-]*(?:/go\\.mod)? h1:[0-9A-Za-z+/]{43}=\\s*$''']
[[rules.allowlists]]
condition = "AND"
paths = ['''(?:^|/)gradle/verification-metadata\\.xml$''']
regexTarget = "match"
regexes = ['''^(?:trusted|ignored)-key id="[0-9A-Fa-f]{16,40}"$''']
[[rules.allowlists]]
condition = "AND"
paths = ['''(?:^|/)gradle\\.lockfile$''']
regexTarget = "line"
regexes = ['''^\\s*[A-Za-z0-9_.-]+:[A-Za-z0-9_.-]+:[A-Za-z0-9_.+-]+=[A-Za-z0-9_,-]+\\s*$''']
[[rules]]
id = "github-pat"
[[rules.allowlists]]
condition = "AND"
paths = ['''(?:^|/)@octokit/auth-token/README\\.md$''']
regexTarget = "match"
regexes = ['''^ghp_PersonalAccessToken0124567890000000[0]$''']
[[rules]]
id = "github-app-token"
[[rules.allowlists]]
condition = "AND"
paths = ['''(?:^|/)@octokit/auth-token/README\\.md$''']
regexTarget = "match"
regexes = ['''^(?:ghs_InstallallationOrActionToken0000000[0]|ghu_InstallationUserToServer00000000000[0])$''']
"""
FACT_KEYS = ("RuleID", "File", "Commit")


@contextlib.contextmanager
def _stored_history() -> Iterator[None]:
	"""Every git this process starts in the block, gitleaks' own included, reads the commits as they are stored
	(GHSA-6mwg-55mf-873w). The scan and the push both run in it, so that the push sends what the scan read."""
	with tempfile.TemporaryDirectory(prefix="factory-git-") as own:
		# The path names no file.
		env = {"GIT_NO_REPLACE_OBJECTS": "1", "GIT_GRAFT_FILE": str(Path(own) / "none")}
		before = {name: os.environ.get(name) for name in env}
		os.environ.update(env)
		try:
			yield
		finally:
			for name, value in before.items():
				if value is None:
					del os.environ[name]
				else:
					os.environ[name] = value


def _git_bytes(repo: Path, *args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
	return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, env=env)


def _accepts(gitdir: Path, log_opts: list[str], env: dict[str, str] | None = None) -> bool:
	return _git_bytes(gitdir, "log", "-n", "1", "--format=", *log_opts, env=env).returncode == 0


def _plain(text: str) -> str:
	"""A committed path may hold control characters or line separators (U+2028 and the like); they must not break a log line."""
	return "".join(ch if ch.isprintable() else "?" for ch in text)


def _findings(report: str, keys: tuple[str, ...]) -> tuple[set[tuple[str, ...]], int]:
	"""(the distinct values of `keys` in each finding, how many findings are not an object). A missing field reads "?"."""
	try:
		items = json.loads(report)
	except ValueError:
		return set(), 0
	if not isinstance(items, list):
		return set(), 0
	found = {tuple(_plain(str(f.get(k) or "?")) for k in keys) for f in items if isinstance(f, dict)}
	return found, sum(not isinstance(f, dict) for f in items)


def run_gitleaks(binary: str, gitdir: Path, log_opts: list[str], env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
	"""Gitleaks' scan of the commits `log_opts` names in `gitdir`, with the factory's settings, from a folder of the factory's.
	Its JSON report is on stdout."""
	with tempfile.TemporaryDirectory(prefix="factory-gitleaks-") as own:
		config = Path(own) / "gitleaks.toml"
		config.write_text(f"[extend]\npath = '''{GITLEAKS_DEFAULTS.as_posix()}'''\n{GITLEAKS_EXEMPT}", encoding="utf-8")
		# The source is the git directory and the working folder is the factory's: gitleaks always reads <source>/.gitleaksignore,
		# so a source inside the checkout would read the branch's file (checked with gitleaks 8.30.1, GHSA-6mwg-55mf-873w).
		# `--report-path -` writes the JSON report to stdout (checked with gitleaks 8.30.1, #66).
		return subprocess.run([binary, "git", f"--log-opts={' '.join(log_opts)}", f"--config={config}", "--ignore-gitleaks-allow",
			"--redact", "--report-format", "json", "--report-path", "-", "--no-banner", str(gitdir)], cwd=own, env=env,
			capture_output=True, text=True, encoding="utf-8", errors="replace")


@_stored_history()
def scan_secrets(repo: Path, base: str, binary: str | None) -> tuple[int, list[str]]:
	"""(0 clean | 1 secret found | 2 scanner error, the lines to log). The lines never hold a matched value."""
	lines = ["== secret scan (before push)"]
	if not binary:
		return 2, [*lines, f"scanner error: gitleaks {gitleaks.VERSION} is not set up: run `{gitleaks.SETUP}`"]
	if not GITLEAKS_DEFAULTS.is_file():
		return 2, [*lines, f"scanner error: the factory's settings for gitleaks {gitleaks.VERSION} are missing ({GITLEAKS_DEFAULTS.name})"]
	if host.git(repo, "fetch", "-q", "origin", base).returncode != 0:
		return 2, [*lines, f"scanner error: could not fetch origin/{base}"]
	commits = f"origin/{base}..HEAD"
	# Gitleaks' own result says nothing if git refused these options, so the same options are first tried on git itself, in the
	# folder gitleaks is given: a refusal is a scanner error, never a pass (#65).
	log_opts = [*GITLEAKS_LOG_OPTS, commits]
	found_dir = _git_bytes(repo, "rev-parse", "--absolute-git-dir")
	if found_dir.returncode != 0:
		return 2, [*lines, "scanner error: could not find the git directory"]
	gitdir = Path(os.fsdecode(found_dir.stdout).strip())
	if os.path.lexists(gitdir / ".gitleaksignore"):
		return 2, [*lines, "scanner error: the git directory holds a .gitleaksignore file; remove it"]
	if not _accepts(gitdir, log_opts):
		return 2, [*lines, "scanner error: git does not accept the log options for gitleaks in the git directory (needs git 2.31 or newer, and a git directory git agrees to run in)"]
	found: set[tuple[str, ...]] = set()
	odd = 0
	with tempfile.TemporaryDirectory(prefix="factory-decoded-") as own:
		try:
			copy = decoded.copy(gitdir, commits, Path(own))
		except (OSError, decoded.Failed) as e:
			return 2, [*lines, f"scanner error: could not decode the branch's files ({e})"]
		scans = [(gitdir, log_opts, FACT_KEYS, None)]
		if copy:
			copy_opts = [*GITLEAKS_LOG_OPTS, *decoded.NEW_COMMITS]
			copy_env = decoded.copy_env()
			if not _accepts(copy, copy_opts, copy_env):
				return 2, [*lines, "scanner error: git does not accept the log options for gitleaks in the decoded copy of the branch's files"]
			scans.append((copy, copy_opts, decoded.FACT_KEYS, copy_env))
		for source, opts, keys, env in scans:
			try:
				r = run_gitleaks(binary, source, opts, env)
			except OSError as e:
				return 2, [*lines, f"scanner error: could not run gitleaks ({type(e).__name__}): delete {Path(binary).parent.as_posix()} and run `{gitleaks.SETUP}`"]
			if r.returncode == 0:
				continue
			if r.returncode != 1:
				return 2, [*lines, f"scanner error: gitleaks exited {r.returncode}"]
			# Rule, file and commit come from the JSON report on stdout (stderr is never read), not from gitleaks' verbose text:
			# that text reprints committed lines, so a committed line could pose as a label. The report's own Match field is never
			# logged. Each finding is read on its own, so one odd finding does not hide the others.
			more, unreadable = _findings(r.stdout, keys)
			if not more:
				return 2, [*lines, "scanner error: gitleaks printed no readable report"]
			found.update(more)
			odd += unreadable
	if not found:
		return 0, lines
	facts = [f"{key + ':':<13}{value}" for finding in sorted(found) for key, value in zip(FACT_KEYS, finding)]
	unread = [f"{odd} more finding(s) could not be read"] if odd else []
	# The verdict comes last, so the printed tail of a long list still holds it.
	return 1, [*lines, *facts, *unread, f"secret found (value masked): {len(found)} finding(s), rule, file and commit above"]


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
	with _stored_history():
		changes = host.git(repo, "status", "--porcelain", "--untracked-files=no").stdout.strip()
	if changes:
		raise Die("uncommitted changes")
	sha = worktree.head(repo)
	log = ctx.logs / f"gate-{sha[:12]}.log"

	found, facts = scan_secrets(repo, base, gitleaks.find(ctx))
	log.write_text("\n".join(facts) + "\n", encoding="utf-8", newline="\n")
	if found:
		why = "secret" if found == 1 else "scanner"
		kept = keep_fail_log(ctx, log)
		runlog.append(ctx, "gate", sha, f"fail:{why}", "0", kept.as_posix())
		print(f"GATE=fail:{why} (not pushed) LOG={kept.as_posix()}")
		_tail(log)
		return 1

	with _stored_history():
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
