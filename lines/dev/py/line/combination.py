"""The commit `factory ship` tests: an approved change with the newest base merged in, the folder the gate runs in, and the
names of the tests that failed there. Nothing here moves a branch or touches a checkout someone works in."""
from __future__ import annotations

import contextlib
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from factory import cleanup, config, host
from factory.context import Context
from factory.ports import Unverified

from . import gate

# What a comment may repeat of a gate's output (the repository can be public): a Python test's dotted name, and the step a
# project's verify.sh says failed. The whole of each has to fit the form, or it is left out.
FAILED_TEST = re.compile(r"\s*(?:FAIL|ERROR): \S+ \((?=[^)]{1,150}\))(\w+(?:\.\w+)+)\)", re.ASCII)
FAILED_STEP = re.compile(r"\s*FAIL ([A-Za-z /.()-]{1,60})\s*")
MAX_NAMES = 10
OWN_FOLDER = re.compile(r"\d+-\d{8}T\d{12}")  # <pr>-<time>, as `checkout` names them


class Trouble(Exception):
	"""Something on this computer kept the change from being tested. The change is not at fault."""


def newest_base(ctx: Context) -> str:
	"""The base's newest commit on origin, fetched now. Raises Unverified: an old one would wrongly answer "up to date"."""
	base = ctx.cfg.get("FACTORY_BASE")
	try:
		newest = host.fetch_base(ctx.repo_root, base)
		host.git(ctx.repo_root, "update-ref", f"refs/remotes/origin/{base}", newest, check=True)  # what `ship.carried` compares with
	except host.GitError as e:
		raise Unverified(f"could not fetch {base} from origin: {e}") from e
	return newest


def holds(ctx: Context, head: str, main: str) -> bool:
	"""Whether the commit `head` already has the commit `main` in it."""
	r = host.git(ctx.repo_root, "merge-base", "--is-ancestor", main, head)
	if r.returncode > 1:
		raise Trouble(f"git could not compare {head[:12]} with {main[:12]}: {r.stderr.strip()}")
	return r.returncode == 0


def build(ctx: Context, head: str, main: str, branch: str) -> str | None:
	"""A merge commit of `main` into `head` as git makes it alone, which `ship.carried` accepts; None when they conflict."""
	made = host.git(ctx.repo_root, "merge-tree", "--write-tree", head, main)
	if made.returncode == 1:
		return None
	if made.returncode == 0:
		made = host.git(ctx.repo_root, "commit-tree", made.stdout.split()[0], "-p", head, "-p", main,
			"-m", f"Merge {ctx.cfg.get('FACTORY_BASE')} into {branch}")
	if made.returncode != 0:
		raise Trouble(f"git could not merge {main[:12]} into {head[:12]}: {made.stderr.strip()}")
	return made.stdout.strip()


def tip(ctx: Context, branch: str) -> str:
	"""The commit origin's branch is at now, or "" when origin has no such branch. Raises Unverified."""
	r = host.git(ctx.repo_root, "ls-remote", "origin", f"refs/heads/{branch}")
	if r.returncode != 0:
		raise Unverified(f"could not read {branch} on origin: {r.stderr.strip()}")
	return r.stdout.partition("\t")[0]


@contextlib.contextmanager
def checkout(ctx: Context, id: str, commit: str) -> Iterator[Path]:
	"""A folder of its own with `commit` checked out, for the block. Detached: git refuses a branch another workspace holds."""
	folder = folders_dir(ctx) / f"{id}-{datetime.now(timezone.utc):%Y%m%dT%H%M%S%f}"
	try:
		folder.parent.mkdir(parents=True, exist_ok=True)
	except OSError as e:
		raise Trouble(f"could not make {folder.parent.as_posix()}: {e}") from e
	try:
		made = host.git(ctx.repo_root, "worktree", "add", "-q", "--detach", str(folder), commit)
		if made.returncode != 0:
			raise Trouble(f"git could not check out {commit[:12]} in {folder.as_posix()}: {made.stderr.strip()}")
		yield folder
	finally:
		_remove(ctx, [folder])


def sweep(ctx: Context) -> None:
	"""Remove what a run that died left behind, by what is on disk: git no longer lists a folder that is half removed. Only
	folders with a name ship gives: people keep worktrees of their own beside the checkout."""
	try:
		left = [f for f in folders_dir(ctx).iterdir() if OWN_FOLDER.fullmatch(f.name)]
	except OSError:  # no gate has made it yet, or it cannot be read; `checkout` says so when a gate needs it
		return
	_remove(ctx, left)


def folders_dir(ctx: Context) -> Path:
	"""Where the gates run: beside the checkout that `ctx.state_dir` belongs to, so that this checkout's ship.lock protects it.
	Outside .git/, where some test runners (Jest) find no tests."""
	return cleanup.worktrees_dir(config.checkout_folder(ctx.repo_root, ctx.state_dir.parent)) / "factory-ship"


def _remove(ctx: Context, folders: list[Path]) -> None:
	for folder in folders:
		with contextlib.suppress(OSError):  # a process still holds it: it stays for the next run
			host.drop_links(folder)
			host.git(ctx.repo_root, "worktree", "remove", "--force", str(folder))
			host.remove_tree(folder)
	host.git(ctx.repo_root, "worktree", "prune")


def failure_log(ctx: Context, sha: str) -> Path | None:
	"""The newest kept log of a gate on the commit whose verify.sh failed, whichever run it was."""
	kept = sorted(ctx.logs.glob(f"gate-{sha[:12]}*-fail-*.log"), key=lambda p: p.stat().st_mtime, reverse=True)
	return next((p for p in kept if gate.VERIFY_LINE in p.read_text(encoding="utf-8", errors="replace")), None)


def failed_names(log: Path) -> list[str]:
	"""What failed according to the log, each once, in order: only names in the two fixed forms, never a line of it."""
	names: dict[str, None] = {}
	for line in log.read_text(encoding="utf-8", errors="replace").splitlines():
		found = FAILED_TEST.match(line) or FAILED_STEP.fullmatch(line)
		if found:
			names[found[1].strip()] = None
	return list(names)
