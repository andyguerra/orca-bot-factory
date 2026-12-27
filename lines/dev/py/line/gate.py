"""gate: the machine gate (instead of CI). Scan for secrets, push the branch, run tools/dev/verify.sh, and write the commit
status `factory/checks` through the forge. Only this command writes that status.

The secret scan runs BEFORE the first push, so no Git object leaves the machine while in doubt; a scanner error also stops it.
It reads the lines each commit adds to files, then the commits' own text.
It runs only the pinned gitleaks that `factory setup-gitleaks` installs (line/gitleaks.py); without it the gate stops (#78).
Only masked facts are written (rule name, file, commit); never the matching line itself.
"""
from __future__ import annotations

import contextlib
import itertools
import json
import os
import shlex
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import IO, Iterator

from factory import host, runlog
from factory.context import Context
from factory.errors import Die, Usage
from factory.ports import CheckState, Forge, Refused, Tracker, Unverified

from . import decoded, gitleaks, worktree

VERIFY = "tools/dev/verify.sh"
KEEP_FAIL_LOGS = 20
STOP_WAIT = 30  # seconds a stopped verify.sh has to end
# Git prints each file's own lines and whole path whatever attributes, drivers and settings this machine's git config holds, and a
# commit's message in UTF-8 (COMMIT_TEXT_KEYS reads it).
GITLEAKS_LOG_OPTS = ("--text", "--encoding=UTF-8", "--no-color", "--no-ext-diff", "--no-textconv", "--src-prefix=a/",
	"--dst-prefix=b/", *decoded.HISTORY)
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
# In the repository commit_texts makes: its commits, the one file each holds, and the fields that name the branch's own commit.
COMMIT_TEXTS = "--glob=refs/texts/*"
COMMIT_TEXT = "(commit message or header)"
COMMIT_TEXT_KEYS = ("RuleID", "File", "Message")


class ScannerError(Exception):
	"""A scan that proves nothing: it stops the gate."""


class PushFailed(Die):
	"""The commit did not reach origin, so nothing was tested."""


@dataclass(frozen=True)
class Outcome:
	result: str  # pass, fail:secret, fail:scanner, fail:verify, fail:workspace-gone, or stopped (the time ran out)
	log: Path
	commits: frozenset[str] = frozenset()  # fail:secret: the commits the findings are in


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


def _git_bytes(repo: Path, *args: str, stdin: bytes = b"", env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
	return subprocess.run(["git", "-C", str(repo), *args], input=stdin, capture_output=True, env=env)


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
		# `--report-path -` writes the JSON report to stdout (checked with gitleaks 8.30.1, #66). `--platform=none` skips the links
		# to findings, whose lookup logs an error for an ordinary remote such as user@host:path (checked with gitleaks 8.30.1).
		return subprocess.run([binary, "git", f"--log-opts={' '.join(log_opts)}", f"--config={config}", "--ignore-gitleaks-allow",
			"--redact", "--report-format", "json", "--report-path", "-", "--platform=none", "--no-banner", str(gitdir)], cwd=own, env=env,
			capture_output=True, text=True, encoding="utf-8", errors="replace")


def commit_texts(gitdir: Path, commits: str, own: Path) -> Path | None:
	"""The git directory of a new repository in the folder `own` with the text of each of `commits` as git stores and pushes it,
	message and headers: one root commit each, whose message is the real commit's id. None when git fails."""
	ids = _git_bytes(gitdir, "rev-list", commits)
	texts = _git_bytes(gitdir, "cat-file", "--batch", stdin=ids.stdout)
	if ids.returncode != 0 or texts.returncode != 0:
		return None
	stream, at = [], 0
	while at < len(texts.stdout):
		head = texts.stdout.index(b"\n", at) + 1
		commit, _, size = texts.stdout[at:head].split()
		at = head + int(size) + 1
		stream.append(b"commit refs/texts/%b\ncommitter factory <factory> 0 +0000\ndata %d\n%b\nM 100644 inline %b\ndata %d\n%b"
			% (commit, len(commit), commit, COMMIT_TEXT.encode(), at - head, texts.stdout[head:at]))
	env = decoded.copy_env()
	made = _git_bytes(own, "init", "-q", "--template=", env=env)
	if made.returncode != 0 or _git_bytes(own, "fast-import", "--quiet", stdin=b"".join(stream), env=env).returncode != 0:
		return None
	return own / ".git"


@_stored_history()
def scan_secrets(repo: Path, base: str, binary: str | None, commits_found: set[str] | None = None) -> tuple[int, list[str]]:
	"""(0 clean | 1 secret found | 2 scanner error, the lines to log). The lines never hold a matched value. The commits the
	findings are in are added to `commits_found`."""
	lines = ["== secret scan (before push)"]
	if not binary:
		return 2, [*lines, f"scanner error: gitleaks {gitleaks.VERSION} is not set up: run `{gitleaks.SETUP}`"]
	if not GITLEAKS_DEFAULTS.is_file():
		return 2, [*lines, f"scanner error: the factory's settings for gitleaks {gitleaks.VERSION} are missing ({GITLEAKS_DEFAULTS.name})"]
	if host.git(repo, "fetch", "-q", "origin", base).returncode != 0:
		return 2, [*lines, f"scanner error: could not fetch origin/{base}"]
	commits = f"origin/{base}..HEAD"
	found_dir = _git_bytes(repo, "rev-parse", "--absolute-git-dir")
	if found_dir.returncode != 0:
		return 2, [*lines, "scanner error: could not find the git directory"]
	gitdir = Path(os.fsdecode(found_dir.stdout).strip())
	if os.path.lexists(gitdir / ".gitleaksignore"):
		return 2, [*lines, "scanner error: the git directory holds a .gitleaksignore file; remove it"]
	try:
		found, odd = _scan(binary, gitdir, (commits,), FACT_KEYS)
		with tempfile.TemporaryDirectory(prefix="factory-decoded-") as own:
			try:
				copy = decoded.copy(gitdir, commits, Path(own))
			except (OSError, decoded.Failed) as e:
				raise ScannerError(f"could not decode the branch's files ({e})") from e
			if copy:
				more, unreadable = _scan(binary, copy, decoded.NEW_COMMITS, decoded.FACT_KEYS, decoded.copy_env(),
					"the decoded copy of the branch's files")
				found |= more
				odd += unreadable
		if not found:
			with tempfile.TemporaryDirectory(prefix="factory-commits-") as own:
				texts = commit_texts(gitdir, commits, Path(own))
				if not texts:
					raise ScannerError("could not read the text of the branch's commits")
				found, odd = _scan(binary, texts, (COMMIT_TEXTS,), COMMIT_TEXT_KEYS, decoded.copy_env(), "the copy of the commits' texts")
	except ScannerError as e:
		return 2, [*lines, f"scanner error: {e}"]
	if not found:
		return 0, lines
	if commits_found is not None:
		commits_found.update(commit for _, _, commit in found)
	facts = [f"{key + ':':<13}{value}" for finding in sorted(found) for key, value in zip(FACT_KEYS, finding)]
	unread = [f"{odd} more finding(s) could not be read"] if odd else []
	# The verdict comes last, so the printed tail of a long list still holds it.
	return 1, [*lines, *facts, *unread, f"secret found (value masked): {len(found)} finding(s), rule, file and commit above"]


def _scan(binary: str, gitdir: Path, commits: tuple[str, ...], keys: tuple[str, ...], env: dict[str, str] | None = None,
		where: str = "the git directory (needs git 2.31 or newer, and a git directory git agrees to run in)") -> tuple[set[tuple[str, ...]], int]:
	"""_findings of one gitleaks run over `commits` in `gitdir`. `keys`: the report's fields for FACT_KEYS."""
	# Gitleaks' own result says nothing if git refused these options, so the same options are first tried on git itself, in the
	# folder gitleaks is given: a refusal is a scanner error, never a pass (#65).
	log_opts = [*GITLEAKS_LOG_OPTS, *commits]
	if _git_bytes(gitdir, "log", "-n", "1", "--format=", *log_opts, env=env).returncode != 0:
		raise ScannerError(f"git does not accept the log options for gitleaks in {where}")
	try:
		r = run_gitleaks(binary, gitdir, log_opts, env)
	except OSError as e:
		raise ScannerError(f"could not run gitleaks ({type(e).__name__}): delete {Path(binary).parent.as_posix()} and run `{gitleaks.SETUP}`") from e
	# Gitleaks logs an ERR line when git reports a problem during the scan; the gate then stops, whatever gitleaks' exit code
	# (checked with gitleaks 8.30.1, GHSA-gx6x-c6f5-p47q). Its stderr can quote anything git printed, so none of it is logged:
	# the person runs git's part of the scan by hand, with the commits themselves left out.
	if "ERR" in r.stderr:
		by_hand = shlex.join(["git", "-C", gitdir.as_posix(), "log", "-p", "-U0", "--output=/dev/null", *log_opts])
		raise ScannerError("git reported a problem while gitleaks read the commits, so the branch is not fully checked: "
			f"run `{by_hand}`, put right what git's message names (a git setting, an environment variable or a file), then run the gate again")
	if r.returncode == 0:
		return set(), 0
	if r.returncode != 1:
		raise ScannerError(f"gitleaks exited {r.returncode}")
	# Rule, file and commit come from the JSON report on stdout (stderr is never logged), not from gitleaks' verbose text:
	# that text reprints committed lines, so a committed line could pose as a label. The report's own Match field is never
	# logged. Each finding is read on its own, so one odd finding does not hide the others.
	found, odd = _findings(r.stdout, keys)
	if not found:
		raise ScannerError("gitleaks printed no readable report")
	return found, odd


def _new_log(ctx: Context, sha: str) -> Path:
	"""An empty log no other run writes to: gate-<sha12>.log, then gate-<sha12>-2.log and so on for more runs on the commit."""
	for n in itertools.count(1):
		log = ctx.logs / (f"gate-{sha[:12]}.log" if n == 1 else f"gate-{sha[:12]}-{n}.log")
		try:
			log.touch(exist_ok=False)
			return log
		except FileExistsError:
			pass


def keep_fail_log(ctx: Context, log: Path) -> Path:
	"""Copy a failed run's (masked) log to its own file named by SHA and failure time. Keeps the newest 20."""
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
	"""Exit code of the gate: 0 pass, 1 fail. Prints `GATE=started <sha12> LOG=<log>` at once, then `GATE=pass LOG=<log>` or
	`GATE=fail:<why> LOG=<log>` and, on failure, the log's tail. Refuses while another gate runs in the workspace."""
	base, branch = worktree.base(ctx), worktree.branch(repo)
	if branch == base:
		raise Die(f"do not run the gate on {base}: it is for a feature branch")
	with _stored_history():
		changes = host.git(repo, "status", "--porcelain", "--untracked-files=no").stdout.strip()
	if changes:
		raise Die("uncommitted changes")
	running = ctx.state_dir / f"gate-{repo.name}.lock"
	with host.lock(running) as held:
		if not held:
			since = datetime.fromtimestamp(running.stat().st_mtime, timezone.utc)
			raise Die(f"another gate has been running in this workspace since {since:%Y-%m-%dT%H:%M:%SZ}: do not start one, wait for "
				"the GATE=pass or GATE=fail line in its output")
		os.utime(running)  # the start time a refused gate reads
		return 0 if run_on(ctx, forge, repo, branch).result == "pass" else 1


def run_on(ctx: Context, forge: Forge, repo: Path, branch: str, over: str = "", limit: float | None = None) -> Outcome:
	"""The gate on the HEAD of `repo`, which is pushed to `branch`. With `over`, `repo` may be detached, and the push happens
	only while origin's branch is still that commit. verify.sh is stopped `limit` seconds from now; the status then stays pending."""
	stop = None if limit is None else time.monotonic() + limit
	base, sha = worktree.base(ctx), worktree.head(repo)
	log = _new_log(ctx, sha)
	print(f"GATE=started {sha[:12]} LOG={log.as_posix()}", flush=True)

	leaking: set[str] = set()
	found, facts = scan_secrets(repo, base, gitleaks.find(ctx), leaking)
	log.write_text("\n".join(facts) + "\n", encoding="utf-8", newline="\n")
	if found:
		why = "secret" if found == 1 else "scanner"
		kept = keep_fail_log(ctx, log)
		runlog.append(ctx, "gate", sha, f"fail:{why}", "0", kept.as_posix())
		print(f"GATE=fail:{why} (not pushed) LOG={kept.as_posix()}")
		_tail(log)
		return Outcome(f"fail:{why}", kept, frozenset(leaking))

	target = (f"--force-with-lease=refs/heads/{branch}:{over}", "origin", f"{sha}:refs/heads/{branch}") if over else ("-u", "origin", branch)
	with _stored_history():
		pushed = host.git(repo, "push", "-q", "--no-follow-tags", *target)
	if pushed.returncode != 0:
		raise PushFailed(f"could not push {branch}: {(pushed.stderr or pushed.stdout).strip()}")
	try:
		already_passed = forge.check(sha) == CheckState.SUCCESS
	except Unverified as e:
		raise Die(f"could not read the gate status on {sha}: {e}") from e
	if not already_passed:  # it stays green unless this run fails it
		_post(forge, sha, CheckState.PENDING, "verify.sh running on the machine")
	with open(log, "ab") as out:
		out.write(f"== {VERIFY}\n".encode())
		out.flush()
		# One file for both streams, as the script wrote them, and growing while it runs.
		code = _verify(repo, out, stop)
	if code is None:
		runlog.append(ctx, "gate", sha, "stopped", "0", log.as_posix())
		print(f"GATE=stopped LOG={log.as_posix()}")
		return Outcome("stopped", log)
	if code == 0:
		_post(forge, sha, CheckState.SUCCESS, f"verify.sh green · log {log.name}")
		runlog.append(ctx, "gate", sha, "pass")
		print(f"GATE=pass LOG={log.as_posix()}")
		return Outcome("pass", log)
	# Cleanup deleted the workspace: Orca removes the files, then .git, then the folder, which on Windows stays while a gate runs
	# in it (removeHostCheckout in src/main/filesystem/host-tree-removal.ts in github.com/stablyai/orca, v1.4.323; #138).
	if not (repo / ".git").exists():
		with open(log, "ab") as out:
			out.write(f"the workspace is gone: {repo} was deleted while verify.sh ran, so this run says nothing about the commit\n".encode())
		kept = keep_fail_log(ctx, log)
		runlog.append(ctx, "gate", sha, "fail:workspace-gone", "0", kept.as_posix())
		print(f"GATE=fail:workspace-gone LOG={kept.as_posix()}")
		_tail(log)
		return Outcome("fail:workspace-gone", kept)
	kept = keep_fail_log(ctx, log)
	_post(forge, sha, CheckState.FAILURE, f"failed: verify · log {kept.name}")
	runlog.append(ctx, "gate", sha, "fail:verify", "0", kept.as_posix())
	print(f"GATE=fail:verify LOG={kept.as_posix()}")
	_tail(log)
	return Outcome("fail:verify", kept)


def _verify(repo: Path, out: IO[bytes], stop: float | None) -> int | None:
	"""verify.sh's exit code, or None when it was still running at `stop` (time.monotonic) and was killed."""
	p = subprocess.Popen([host.find_bash(), VERIFY], cwd=repo, stdout=out, stderr=subprocess.STDOUT,
		start_new_session=stop is not None and not host.WINDOWS)  # its own process group, which kill_tree needs
	try:
		return p.wait(None if stop is None else max(0, stop - time.monotonic()))
	except subprocess.TimeoutExpired:
		host.kill_tree(p.pid)
		with contextlib.suppress(subprocess.TimeoutExpired):
			p.wait(STOP_WAIT)
		return None
	except BaseException:  # Ctrl-C: verify.sh ends with the gate
		host.kill_tree(p.pid)  # does nothing on POSIX to a verify.sh without a group of its own
		p.kill()
		raise


def run(ctx: Context, tracker: Tracker, forge: Forge, args: list[str]) -> int:
	if args:
		raise Usage("gate")
	return gate(ctx, forge, worktree.top())
