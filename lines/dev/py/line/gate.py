"""gate: the machine gate (instead of CI). Scan for secrets, push the branch, refuse it when its own settings are broken, run the base
branch's tools/dev/verify.sh on the branch's files, and write the commit status `factory/checks` through the forge. Only this command writes that status.

The secret scan runs BEFORE the first push, so no Git object leaves the machine while in doubt; a scanner error also stops it.
It reads the lines each commit adds to files, then the commits' own text and the names of the files and folders they add.
`factory escalate` and `factory push` push through the same function.
It runs only the pinned gitleaks that `factory setup-gitleaks` installs (line/gitleaks.py); without it the gate stops (#78).
Only masked facts are written (rule name, file, commit); never the matching line itself.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import re
import shlex
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import BinaryIO, Iterable, Iterator

from factory import cleanup, config, host, runlog
from factory.context import Context
from factory.errors import Die, Usage
from factory.ports import CheckState, Forge, Refused, Tracker, Unverified

from . import decoded, gitleaks, worktree

VERIFY = "tools/dev/verify.sh"
VERIFY_LINE = f"== {VERIFY} from "  # opens the log line before VERIFY's own output
SETTINGS_FAILED = "FAIL settings files"  # opens what the log says about the branch's broken settings, in the form of combination.FAILED_STEP
KEEP_FAIL_LOGS = 20
STOP_WAIT = 30  # seconds a stopped VERIFY has to end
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
# In the repository commit_texts makes: its commits, the two files each holds, and the fields that name the branch's own commit.
COMMIT_TEXTS = "--glob=refs/texts/*"
COMMIT_TEXT = "(commit message or header)"
NAME_TEXT = "(file or folder name)"
COMMIT_TEXT_KEYS = ("RuleID", "File", "Message")
# What the log prints for a file with a finding when its path matches a rule too.
HIDDEN_NAME = "(not shown: this file or folder name holds a secret)"
# Where _name_lines cuts a path: at every byte that is no part of a key.
NAME_CUT = re.compile(rb"[^\w=+~-]+")


class ScannerError(Exception):
	"""A scan that proves nothing: it stops the gate."""


class NoScript(Exception):
	"""The base branch has no VERIFY the gate can run; the message says why."""


class PushFailed(Die):
	"""The commit did not reach origin, so nothing was tested."""


@dataclass(frozen=True)
class Outcome:
	"""True only for a commit that was pushed and, when the gate ran, passed."""
	result: str  # pushed, pass, stopped (the time ran out), or fail: with secret, scanner, verify-source, moved, settings, verify or workspace-gone
	log: Path
	commits: frozenset[str] = frozenset()  # fail:secret: the commits the findings are in

	def __bool__(self) -> bool:
		return self.result in ("pushed", "pass")


@contextlib.contextmanager
def _stored_history() -> Iterator[None]:
	"""Every git this process starts in the block, gitleaks' own included, reads the commits as they are stored
	(GHSA-6mwg-55mf-873w, GHSA-3prw-mgmj-c3h5). The scan and the push both run in it, so that the push sends what the scan read."""
	with tempfile.TemporaryDirectory(prefix="factory-git-") as own:
		# The path names no file.
		env = {"GIT_NO_REPLACE_OBJECTS": "1", "GIT_GRAFT_FILE": str(Path(own) / "none")}
		count = int(os.environ.get("GIT_CONFIG_COUNT") or 0)  # added after the settings the environment already holds
		env |= {"GIT_CONFIG_COUNT": str(count + 1), f"GIT_CONFIG_KEY_{count}": "core.commitGraph", f"GIT_CONFIG_VALUE_{count}": "false"}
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


def git_env_problem() -> str:
	"""Why git runs no command in this environment: a GIT_CONFIG_COUNT it cannot read. "" when it can."""
	count = os.environ.get("GIT_CONFIG_COUNT", "").strip()
	return "" if not count or count.removeprefix("+").isdecimal() else "GIT_CONFIG_COUNT in this environment is not a count git accepts, so git does not run"


def _git_bytes(repo: Path, *args: str, stdin: bytes = b"", env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
	return subprocess.run(["git", "-C", str(repo), *args], input=stdin, capture_output=True, env=env, check=False)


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
			capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)


def _name_lines(paths: Iterable[bytes]) -> bytes:
	"""`paths` as the scan reads them: each one whole, then each folder's and file's name, then the pieces of it, because many rules
	want a space or the end of the line after a key. A line with only "/", which is no name, keeps two of them from being read as one."""
	lines = dict.fromkeys(line for path in paths for line in (path, *path.split(b"/"), *NAME_CUT.split(path)))
	return b"".join(line + b"\n/\n" for line in lines)


def _added_names(gitdir: Path, ids: bytes) -> dict[bytes, list[bytes]] | None:
	"""The paths each commit in `ids` adds, a renamed file's new one included; for a merge, those that none of its parents has.
	None when git fails."""
	# With core.worktree set (a project that is itself a submodule) git reads the checkout's .gitmodules, which can leave a submodule
	# out of a diff; the last option keeps it in (checked with git 2.56).
	r = _git_bytes(gitdir, "diff-tree", "--stdin", "-r", "-z", "--root", "-c", "--ignore-submodules=none", stdin=ids)
	if r.returncode != 0:
		return None
	names: dict[bytes, list[bytes]] = {}
	commit, fields = b"", iter(r.stdout.split(b"\0"))
	for field in fields:
		if not field.startswith(b":"):
			commit = field
			continue
		path = next(fields)
		if not field.split(b" ")[-1].strip(b"A"):  # one letter per parent
			names.setdefault(commit, []).append(path)
	return names


def _text_repository(own: Path, texts: Iterable[tuple[bytes, list[tuple[bytes, bytes]]]]) -> Path | None:
	"""The git directory of a new repository in the folder `own` with a root commit for each (message, files) of `texts`, which
	COMMIT_TEXTS names. None when git fails."""
	stream = io.BytesIO()
	for message, files in texts:
		decoded.write_commit(stream, f"refs/texts/{message.decode()}", message, files)
	env = decoded.copy_env()
	made = _git_bytes(own, "init", "-q", "--template=", env=env)
	if made.returncode != 0 or _git_bytes(own, "fast-import", "--quiet", stdin=stream.getvalue(), env=env).returncode != 0:
		return None
	return own / ".git"


def commit_texts(gitdir: Path, commits: str, own: Path) -> Path | None:
	"""The git directory of a new repository in the folder `own` with the text of each of `commits` as git stores and pushes it,
	message and headers, and the names it adds: one root commit each, whose message is the real commit's id. None when git fails."""
	ids = _git_bytes(gitdir, "rev-list", commits)
	texts = _git_bytes(gitdir, "cat-file", "--batch", stdin=ids.stdout)
	names = _added_names(gitdir, ids.stdout)
	if ids.returncode != 0 or texts.returncode != 0 or names is None:
		return None
	entries, at = [], 0
	while at < len(texts.stdout):
		head = texts.stdout.index(b"\n", at) + 1
		commit, _, size = texts.stdout[at:head].split()
		at = head + int(size) + 1
		text = texts.stdout[head:at - 1]
		if b"\0" in text:
			raise ScannerError(f"the text of commit {commit.decode()} holds a NUL byte, which `git commit` never writes: make that commit again")
		entries.append((commit, [(COMMIT_TEXT.encode(), text), (NAME_TEXT.encode(), _name_lines(names.get(commit, ())))]))
	return _text_repository(own, entries)


def _hide_names(binary: str, found: set[tuple[str, ...]]) -> set[tuple[str, ...]]:
	"""`found` with HIDDEN_NAME for each file whose path, as the log would print it, matches a rule itself."""
	files = sorted({file for _, file, _ in found})
	with tempfile.TemporaryDirectory(prefix="factory-names-") as own:
		names = _text_repository(Path(own), ((b"%d" % i, [(NAME_TEXT.encode(), _name_lines([file.encode()]))]) for i, file in enumerate(files)))
		if not names:
			raise ScannerError("could not check the names of the files with a finding")
		secret, _ = _scan(binary, names, (COMMIT_TEXTS,), COMMIT_TEXT_KEYS, decoded.copy_env(), "the copy of the files' names")
	numbers = {number for _, _, number in secret}
	hidden = {file for i, file in enumerate(files) if str(i) in numbers}
	return {(rule, HIDDEN_NAME if file in hidden else file, commit) for rule, file, commit in found}


@_stored_history()
def scan_secrets(repo: Path, base: str, binary: str | None, commit: str = "HEAD", leaking: set[str] | None = None) -> tuple[int, list[str]]:
	"""Scan the commits that `commit` adds to origin's `base`: (0 clean | 1 secret found | 2 scanner error, the lines to log).
	The lines never hold a matched value. The commits the findings are in are added to `leaking`."""
	lines = ["== secret scan (before push)"]
	if not binary:
		return 2, [*lines, f"scanner error: gitleaks {gitleaks.VERSION} is not set up: run `{gitleaks.SETUP}`"]
	if not GITLEAKS_DEFAULTS.is_file():
		return 2, [*lines, f"scanner error: the factory's settings for gitleaks {gitleaks.VERSION} are missing ({GITLEAKS_DEFAULTS.name})"]
	try:
		commits = f"{host.fetch_base(repo, base)}..{commit}"
	except host.GitError:
		return 2, [*lines, f"scanner error: could not fetch origin/{base}"]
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
		if found:
			found = _hide_names(binary, found)
		else:
			with tempfile.TemporaryDirectory(prefix="factory-commits-") as own:
				texts = commit_texts(gitdir, commits, Path(own))
				if not texts:
					raise ScannerError("could not read the text of the branch's commits")
				found, odd = _scan(binary, texts, (COMMIT_TEXTS,), COMMIT_TEXT_KEYS, decoded.copy_env(), "the copy of the commits' texts")
	except ScannerError as e:
		return 2, [*lines, f"scanner error: {e}"]
	if not found:
		return 0, lines
	if leaking is not None:
		leaking.update(where for _, _, where in found)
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
	n = 1
	while True:
		log = ctx.logs / (f"gate-{sha[:12]}.log" if n == 1 else f"gate-{sha[:12]}-{n}.log")
		try:
			log.touch(exist_ok=False)
			return log
		except FileExistsError:
			n += 1


def keep_fail_log(ctx: Context, log: Path) -> Path:
	"""Copy a failed run's (masked) log to its own file named by SHA and failure time. Keeps the newest 20."""
	kept = log.with_name(f"{log.stem}-fail-{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}.log")
	shutil.copyfile(log, kept)
	older = sorted(ctx.logs.glob("gate-*-fail-*.log"), key=lambda p: p.stat().st_mtime, reverse=True)[KEEP_FAIL_LOGS:]
	for p in older:
		p.unlink(missing_ok=True)
	return kept


def _stop_before_push(ctx: Context, sha: str, log: Path, why: str, commits: Iterable[str] = ()) -> Outcome:
	kept = keep_fail_log(ctx, log)
	runlog.append(ctx, "gate", sha, f"fail:{why}", "0", kept.as_posix())
	print(f"GATE=fail:{why} (not pushed) LOG={kept.as_posix()}")
	_tail(log)
	return Outcome(f"fail:{why}", kept, frozenset(commits))


@_stored_history()
def _base_script(repo: Path, base: str, sha: str) -> tuple[bytes, str, str, str]:
	"""VERIFY as origin/<base> has it, the log line that names its commit, a note when `sha` changes the script ("" when not), and
	one for a failed run when the base has changed it since `sha` last had the base ("" when not, or when git cannot tell)."""
	try:
		commit, script = host.read_base(repo, base, VERIFY)
	except host.GitError as e:
		raise NoScript(f"could not read {VERIFY} from origin/{base}: {e}") from e
	if script is None:
		raise NoScript(f"origin/{base} has no {VERIFY}: it has to be merged there first")
	if b"BASH_SOURCE" in script:  # empty in _run_script, so a script that reads it can pass with no check run
		raise NoScript(f"{VERIFY} on origin/{base} names BASH_SOURCE, which is empty in the gate: it has to use $0")

	def changed(since: str, by: str) -> bool:
		return host.git(repo, "diff", "--quiet", f"{since}...{by}", "--", VERIFY).returncode == 1
	note = f"this branch changes {VERIFY}: the change takes effect only after it merges\n" if changed(commit, sha) else ""
	behind = (f"{base}'s {VERIFY} has changed since this branch last had {base}: merge origin/{base} into the branch, then run the "
		"gate again\n") if changed(sha, commit) else ""
	return script, f"{VERIFY_LINE}origin/{base} at {commit}\n", note, behind


@_stored_history()
def broken_settings(ctx: Context, repo: Path, sha: str) -> list[str]:
	"""What is wrong with the settings files as `sha` has them, one "<file>:<line>: <problem>" each. Raises GitError when git
	cannot read them."""
	return config.check_commit(repo, sha, ctx.cfg.catalog)


def _run_script(script: bytes, repo: Path, out: BinaryIO, stop: float | None) -> int | None:
	"""Run the base's VERIFY in `repo` and return its exit code, or None when it was still running at `stop` (time.monotonic) and
	was killed. Bash evaluates the text of a copy kept outside the checkout,
	with $0 set to VERIFY: the script finds the branch's files from its own path, and the checkout gets no extra file. The copy
	is not sourced, so a script that asks whether it is runs its checks."""
	with tempfile.TemporaryDirectory(prefix="factory-verify-") as own:
		copy = Path(own) / "verify.sh"
		copy.write_bytes(script)
		# One file for both streams, as the script wrote them, and growing while it runs.
		p = subprocess.Popen([host.find_bash(), "-c", 'text=$(cat "$1") || exit 1; shift; eval "$text"', VERIFY, copy.as_posix()],
			cwd=repo, stdout=out, stderr=subprocess.STDOUT,
			start_new_session=stop is not None and not host.WINDOWS)  # its own process group, which kill_tree needs
		try:
			return p.wait(None if stop is None else max(0, stop - time.monotonic()))
		except subprocess.TimeoutExpired:
			host.kill_tree(p.pid)
			with contextlib.suppress(subprocess.TimeoutExpired):
				p.wait(STOP_WAIT)
			return None
		except BaseException:  # Ctrl-C: VERIFY ends with the gate
			host.kill_tree(p.pid)  # does nothing on POSIX to a VERIFY without a group of its own
			p.kill()
			raise


def _tail(log: Path, n: int = 40) -> None:
	print("\n".join(log.read_text(encoding="utf-8", errors="replace").splitlines()[-n:]))


def _post(forge: Forge, sha: str, state: CheckState, description: str) -> None:
	try:
		forge.set_check(sha, state, description)
	except Refused as e:
		raise Die(f"could not write the gate status on {sha}: {e}") from e


@_stored_history()
def scan_and_push(ctx: Context, repo: Path, base: str, branch: str, sha: str, log: Path | None = None, over: str = "") -> Outcome:
	"""Scan the commits `sha` adds to origin's `base`, then push exactly `sha` as `branch` and nothing else, whatever this machine's
	git settings say. No other code pushes a work branch (GHSA-3prw-mgmj-c3h5). With `over`, git pushes only while origin's branch
	is still that commit. The outcome is false when the scan stopped the push, after printing `GATE=fail:<why> (not pushed)
	LOG=<log>` and the log's tail. Raises PushFailed."""
	if branch in ("", "HEAD"):
		raise Die("no branch is checked out: nothing pushed")
	log = log or _new_log(ctx, sha)
	leaking: set[str] = set()
	found, facts = scan_secrets(repo, base, gitleaks.find(ctx), sha, leaking)
	log.write_text("\n".join(facts) + "\n", encoding="utf-8", newline="\n")
	if found:
		return _stop_before_push(ctx, sha, log, "secret" if found == 1 else "scanner", leaking)
	lease = [f"--force-with-lease=refs/heads/{branch}:{over}"] if over else []
	pushed = host.git(repo, "push", "-q", "--no-follow-tags", "--no-recurse-submodules", *lease, "origin", f"{sha}:refs/heads/{branch}")
	if pushed.returncode != 0:
		raise PushFailed(f"could not push {branch}: {(pushed.stderr or pushed.stdout).strip()}")
	if not over:  # else `branch` is not checked out here, and the settings are the main checkout's too
		# What `push -u` records; it records nothing when the source is a commit.
		for key, value in ((f"branch.{branch}.remote", "origin"), (f"branch.{branch}.merge", f"refs/heads/{branch}")):
			made = host.git(repo, "config", key, value)
			if made.returncode != 0:
				print(f"could not set {key}, so {branch} here does not follow the branch just pushed: {(made.stderr or made.stdout).strip()}")
	now = worktree.head(repo)
	if now != sha:
		print(f"{branch} is now at {now[:12]}: only {sha[:12]} was scanned and pushed")
	return Outcome("pushed", log)


@contextlib.contextmanager
def alone_in(ctx: Context, repo: Path) -> Iterator[None]:
	"""Hold the workspace `repo` for the block, as a gate does while it runs. Refuses while another process holds it."""
	running = cleanup.gate_lock(ctx, repo)
	with host.lock(running) as held:
		if not held:
			since = datetime.fromtimestamp(running.stat().st_mtime, timezone.utc)
			raise Die(f"another gate has been running in this workspace since {since:%Y-%m-%dT%H:%M:%SZ}: do not start one, wait for "
				"the GATE=pass or GATE=fail line in its output")
		os.utime(running)  # the start time a refused gate reads
		yield


def uncommitted(repo: Path) -> str:
	"""The changes to tracked files that are not committed, as `git status` lists them; "" for none."""
	with _stored_history():
		return host.git(repo, "status", "--porcelain", "--untracked-files=no", check=True).stdout.strip()


def gate(ctx: Context, forge: Forge, repo: Path) -> int:
	"""Exit code of the gate: 0 pass, 1 fail. Prints `GATE=started <sha12> LOG=<log>` at once, then `GATE=pass LOG=<log>` or
	`GATE=fail:<why> LOG=<log>` and, on failure, the log's tail. Refuses while another gate runs in the workspace."""
	base, branch = worktree.base(ctx), worktree.branch(repo)
	if branch == base:
		raise Die(f"do not run the gate on {base}: it is for a feature branch")
	if branch in ("", "HEAD"):
		raise Die("no branch is checked out: nothing pushed")
	if uncommitted(repo):
		raise Die("uncommitted changes")
	with alone_in(ctx, repo):
		return 0 if run_on(ctx, forge, repo, branch) else 1


def _moved(repo: Path, sha: str) -> bool:
	"""The checkout is not on `sha` any more, or cannot be read."""
	return host.git(repo, "rev-parse", "HEAD").stdout.strip() != sha


def _fail_moved(ctx: Context, sha: str, log: Path) -> Outcome:
	kept = keep_fail_log(ctx, log)
	runlog.append(ctx, "gate", sha, "fail:moved", "0", kept.as_posix())
	print(f"GATE=fail:moved (the branch has moved off {sha[:12]}: run the gate again) LOG={kept.as_posix()}")
	_tail(log)
	return Outcome("fail:moved", kept)


def run_on(ctx: Context, forge: Forge, repo: Path, branch: str, over: str = "", limit: float | None = None) -> Outcome:
	"""The gate on the HEAD of `repo`, which is pushed to `branch` (`over`: see scan_and_push) and may be detached. VERIFY is
	stopped `limit` seconds from now; the status then stays pending. Raises GitError when git cannot read the settings files."""
	stop = None if limit is None else time.monotonic() + limit
	base, sha = worktree.base(ctx), worktree.head(repo)
	log = _new_log(ctx, sha)
	print(f"GATE=started {sha[:12]} LOG={log.as_posix()}", flush=True)
	try:
		script, source, note, behind = _base_script(repo, base, sha)
	except NoScript as e:
		log.write_text(f"{e}. The branch's own copy is never run instead.\n", encoding="utf-8", newline="\n")
		return _stop_before_push(ctx, sha, log, "verify-source")
	pushed = scan_and_push(ctx, repo, base, branch, sha, log, over)
	if not pushed:
		return pushed
	if _moved(repo, sha):
		return _fail_moved(ctx, sha, log)
	if wrong := broken_settings(ctx, repo, sha):  # after the scan: it quotes the branch's lines
		with open(log, "ab") as out:
			out.write("\n".join([SETTINGS_FAILED, "== this branch's own settings are broken; merged, they would stop every command, a repair's gate too, or hold lines that do not count", *wrong, ""]).encode())
		return _failed(ctx, forge, sha, log, "settings")
	try:
		already_passed = forge.check(sha) == CheckState.SUCCESS
	except Unverified as e:
		raise Die(f"could not read the gate status on {sha}: {e}") from e
	if not already_passed:  # it stays green unless this run fails it
		_post(forge, sha, CheckState.PENDING, "verify.sh running on the machine")
	with open(log, "ab") as out:
		out.write(f"{source}{note}".encode())
		out.flush()
		code = _run_script(script, repo, out, stop)
	if code is None:
		runlog.append(ctx, "gate", sha, "stopped", "0", log.as_posix())
		print(f"GATE=stopped LOG={log.as_posix()}")
		return Outcome("stopped", log)
	# Without its .git the checkout cannot be read; after a failed verify.sh the check for a deleted workspace below says so.
	if _moved(repo, sha) and (code == 0 or (repo / ".git").exists()):
		if not already_passed:
			_post(forge, sha, CheckState.FAILURE, "the branch moved while verify.sh ran: run the gate again")
		return _fail_moved(ctx, sha, log)
	if code == 0:
		_post(forge, sha, CheckState.SUCCESS, f"verify.sh green · log {log.name}")
		runlog.append(ctx, "gate", sha, "pass")
		print(f"GATE=pass LOG={log.as_posix()}\n{note}", end="")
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
	if behind:
		own_line = "" if log.read_bytes().endswith(b"\n") else "\n"
		with open(log, "ab") as out:
			out.write(f"{own_line}{behind}".encode())
	return _failed(ctx, forge, sha, log, "verify", note + behind)


def _failed(ctx: Context, forge: Forge, sha: str, log: Path, why: str, note: str = "") -> Outcome:
	kept = keep_fail_log(ctx, log)
	_post(forge, sha, CheckState.FAILURE, f"failed: {why} · log {kept.name}")
	runlog.append(ctx, "gate", sha, f"fail:{why}", "0", kept.as_posix())
	print(f"GATE=fail:{why} LOG={kept.as_posix()}\n{note}", end="")
	_tail(log)
	return Outcome(f"fail:{why}", kept)


def run(ctx: Context, tracker: Tracker, forge: Forge, args: list[str]) -> int:
	if args:
		raise Usage("gate")
	return gate(ctx, forge, worktree.top())
