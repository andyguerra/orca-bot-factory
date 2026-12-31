"""`factory cleanup`: removes bot-* worktrees through Orca (`orca worktree rm`), so they leave the bot's place on the board,
together with the worker workspaces Orca lists under them (and theirs). Two ways to call it:
  factory cleanup <worktree>...   at the end of each run (RUN.md step 5): remove the finished run's worktree now.
  factory cleanup                 at the start of each run (`factory start`): sweep every bot-* older than
                                  FACTORY_WT_MAX_AGE_HOURS hours, a safety net for runs that died midway or skipped step 5.
                                  It skips a workspace whose run holds a lease (lease.py `ws`), however old: a builder may run
                                  longer than that, or the computer was off (#228). A lease it cannot read: it removes nothing.
Only a clean worktree (no uncommitted changes) whose HEAD is already on a remote branch is removed, each workspace judged
on its own, and a sweep never removes the worktree it runs in. A worktree that must stay (dirty or unpushed) still loses
its build folder (FACTORY_SHARED_TARGET, default `target/`) so the disk does not fill. With FACTORY_SHARED_TARGET set, `factory start` makes
that folder a link (symlink, or a junction on Windows) to the station's shared build folder. Removing a worktree removes
the link and never what it points at: git for Windows stops at a junction and leaves it behind, and a delete that followed
one would wipe the shared build, so every link goes first (host.drop_links).

In use (#138): Windows cannot delete a folder some process works in. Orca has then removed the files and git's record, and
still lists the workspace (Orca.list_worktrees). The end of a run first waits for a gate that still runs there, and retries a
delete refused as in use. A sweep does neither, as the next one tries again; it also removes the bot-* workspaces that Orca
lists, git does not, and whose folder is empty or gone.

Workers: a worktree that stays keeps its workers. A worker's workspace goes only once Orca shows its agent finished;
until then it and every workspace above it stay. A worker that stays keeps its build folder too: its agent may be using it.
"""
from __future__ import annotations

import contextlib
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Iterator, TextIO

from . import host, lease
from .context import Context
from .orca import Orca

GATE_WAIT = 30 * 60  # seconds the end of a run waits for a gate in its workspace: a background command's limit (RUN.md)
# In Orca's messages for a workspace in use: the first on the first try, one of the others on a retry once git's record is gone,
# even for an empty folder (removalFailureMessage and buildNonEmptyLeftoverError in src/main/filesystem/host-tree-removal-failure.ts in
# github.com/stablyai/orca; seen with v1.4.323).
IN_USE = ("open in another program", "another process may still be writing to it", "Processes still running in this folder")
IN_USE_RETRIES = 6
IN_USE_PAUSE_SECONDS = 5


def main_checkout(ctx: Context) -> Path:
	"""The checkout whose worktrees to clean: FACTORY_CLEANUP_MAIN (for tests), else FACTORY_MAIN_CHECKOUT."""
	return Path(host.native_path(os.environ.get("FACTORY_CLEANUP_MAIN") or ctx.cfg.get("FACTORY_MAIN_CHECKOUT")))


def worktrees_dir(main: Path) -> Path:
	"""<main>-wt, next to the main checkout: the stations' shared build folders (.targets), and older runs' worktrees."""
	return main.with_name(main.name + "-wt")


def gate_lock(ctx: Context, workspace: Path) -> Path:
	"""The lock a gate holds while it runs in `workspace` (line/gate.py)."""
	return ctx.state_dir / f"gate-{workspace.name}.lock"


@contextlib.contextmanager
def _no_gate(ctx: Context, d: Path, wait: float, out: TextIO) -> Iterator[bool]:
	"""Holds the gate lock of `d`, if a gate ever made one, for the block; yields False when a gate still runs there after `wait`
	seconds."""
	lock = gate_lock(ctx, d)
	if not lock.exists():
		yield True
		return
	with host.lock(lock) as free:
		if free or not wait:
			yield free
			return
	print(f"waiting for the gate in {d.as_posix()} to end (up to {wait / 60:g} minutes)", file=out, flush=True)
	with host.lock(lock, wait) as free:
		yield free


def _git_worktrees(main: Path, check: bool = False) -> list[Path]:
	"""Every worktree git lists, one whose folder is gone too."""
	lines = host.git(main, "worktree", "list", "--porcelain", check=check).stdout.splitlines()
	return [Path(host.native_path(line[len("worktree "):])) for line in lines if line.startswith("worktree ")]


def bot_worktrees(main: Path) -> list[Path]:
	"""The main checkout's bot-* worktrees, wherever they are: Orca makes them in its own workspace folder, older runs
	made them in <main>-wt."""
	found = []
	for path in _git_worktrees(main):
		try:
			d = path.resolve(strict=True)
		except OSError:  # gone from disk, left for the prune
			continue
		if d.name.startswith("bot-"):
			found.append(d)
	return found


def _forgotten(orca: Orca, main: Path) -> list[Path]:
	"""The bot-* workspaces of this repo that Orca lists and git does not. Orca is read first: a workspace made in between is
	then in git's list only. Raises GitError when git cannot list, which would make every workspace look forgotten."""
	rows = orca.list_worktrees(main.as_posix()) or []
	paths = [Path(host.native_path(r["path"])).resolve() for r in rows if r.get("path") and not r.get("removing")]
	known = {p.resolve() for p in _git_worktrees(main, check=True)}
	return sorted(p for p in paths if p.name.startswith("bot-") and p not in known)


def _empty_or_gone(d: Path) -> bool:
	try:
		return not any(d.iterdir())
	except FileNotFoundError:
		return True
	except OSError:
		return False


def on_a_remote(d: Path) -> bool:
	"""Whether the checked-out commit of `d` is already on a remote branch."""
	r = host.git(d, "branch", "-r", "--contains", "HEAD")
	return r.returncode == 0 and bool(r.stdout.strip())


def _keep_reason(d: Path) -> str:
	"""Why this worktree must stay; empty when it can go."""
	status = host.git(d, "status", "--porcelain")
	if status.returncode != 0:
		return "not a git worktree"
	if status.stdout.strip():
		return "uncommitted changes"
	return "" if on_a_remote(d) else "HEAD not pushed to a remote"


def _working(orca: Orca, d: Path) -> str:
	"""Why a worker's workspace must stay because an agent there has not finished its turn; empty when it can go."""
	agents = orca.agents(d.as_posix())
	if agents is None:
		return "Orca does not say whether its agent has finished"
	busy = [a.get("state") for a in agents if a.get("state") != "done"]
	return f"its agent is still {busy[0]}" if busy else ""


def _remove_worktree(orca: Orca, d: Path, retries: int) -> str:
	""""" when `d` is gone, else why not. Links first (see the module docstring), then Orca, again up to `retries` times while
	the folder is in use, then whatever git left."""
	host.drop_links(d)
	why = orca.remove_worktree(f"path:{d.as_posix()}")
	while retries and any(m in why for m in IN_USE):
		time.sleep(IN_USE_PAUSE_SECONDS)
		why = orca.remove_worktree(f"path:{d.as_posix()}")
		retries -= 1
	if why:
		return why if d.exists() else ""
	if d.exists():  # git for Windows can leave an empty folder behind
		try:
			host.remove_tree(d)
		except OSError as e:
			return str(e)
	return ""


def _children(orca: Orca, d: Path) -> list[Path]:
	"""The worker workspaces Orca lists under `d`. Raises subprocess.TimeoutExpired when Orca does not answer."""
	paths = []
	for id in (orca.worktree(f"path:{d.as_posix()}") or {}).get("childWorktreeIds") or []:
		child = orca.worktree(f"id:{id}")
		if child and child.get("path"):
			paths.append(Path(host.native_path(child["path"])))
	return paths


def run(ctx: Context, worktrees: list[str], *, main: Path | None = None, here: Path | None = None,  # noqa: C901 older than the limit (#177)
		hours: int | None = None, out: TextIO | None = None, err: TextIO | None = None, orca: Orca | None = None,
		patient: bool = True) -> int:
	"""Clean the given worktrees, or sweep when none are given. Returns the exit code: 1 when a worktree that should
	have gone could not be removed (logged to errors.log for the Medic, and the rest still go), else 0. With `patient` off it
	neither waits for a gate nor retries a delete, for a caller on a precheck's 120 seconds: a later sweep does the rest."""
	out, err = out or sys.stdout, err or sys.stderr
	orca = orca or Orca()
	main = main or main_checkout(ctx)
	here = (here or Path.cwd()).resolve()
	hours = ctx.cfg.int("FACTORY_WT_MAX_AGE_HOURS") if hours is None else hours
	build = ctx.cfg.get("FACTORY_SHARED_TARGET") or "target"  # empty = not shared, but a run may still have made its own
	bots = bot_worktrees(main)
	gate_wait, retries = (GATE_WAIT, IN_USE_RETRIES) if worktrees and patient else (0, 0)
	failed = False

	def remove(d: Path) -> None:
		nonlocal failed
		why = _remove_worktree(orca, d, retries)
		if not why:
			print(f"removed {d.as_posix()}", file=out)
		else:  # still there (e.g. locked): log it for the Medic, go on with the next
			msg = f"factory cleanup: could not remove {d.as_posix()}: {why}"
			print(msg, file=err)
			ctx.log_error(msg)
			failed = True

	def clean_one(d: Path, worker: bool = False) -> bool:
		"""Remove `d` and the workers under it that can go. True when a gate, or a worker's agent, there or under it has not
		finished: that keeps every workspace above it too, as the run is not over."""
		with _no_gate(ctx, d, gate_wait, out) as free:
			if free:
				return clean_idle(d, worker)
		print(f"kept {d.as_posix()} (a gate is still running in it)", file=err)
		return True

	def clean_idle(d: Path, worker: bool) -> bool:
		"""clean_one, once no gate runs in `d`."""
		running = False
		why = _keep_reason(d)
		if not why and worker:
			why = _working(orca, d)
			running = bool(why)
		if not why:  # workers before their parent, so none is left under a removed parent; a kept parent keeps them all
			try:
				running = any([clean_one(child, worker=True) for child in _children(orca, d)])
				why = "a worker under it has not finished" if running else ""
			except subprocess.TimeoutExpired as e:  # logged, so the Medic sees an Orca that hangs on lookups
				running, why = True, "Orca does not say whether it has workers"
				ctx.log_error(f"factory cleanup: kept {d.as_posix()}: orca worktree show timed out after {e.timeout:g}s")
		if why and worker:  # untouched: its agent may still be building there, or its uncommitted work is not done
			return running
		if why:
			link = d / build
			try:
				if link.is_symlink() or link.exists():
					host.remove_tree(link)
					print(f"kept {d.as_posix()} ({why}), removed {build}/", file=out)
			except OSError as e:
				print(f"kept {d.as_posix()} ({why}), could not remove {build}/: {e}", file=err)
			return running
		remove(d)
		return False

	if worktrees:
		for arg in worktrees:
			try:
				d = Path(host.native_path(arg)).resolve(strict=True)
			except OSError:
				continue
			if d in bots:
				clean_one(d)
			else:
				print(f"skipping {d.as_posix()}: not a bot-* worktree", file=err)
	else:
		cutoff = time.time() - hours * 3600
		held = lease.workspaces(ctx.state_dir)
		if held is None:
			print("factory cleanup: a lease cannot be read, so nothing is swept", file=err)
			bots, held = [], set()
		for d in sorted(bots):
			try:
				if d.name in held or not d.is_dir() or here == d or d in here.parents or d.stat().st_mtime > cutoff:
					continue
			except OSError:  # another run just removed it
				continue
			clean_one(d)
	host.git(main, "worktree", "prune")
	if not worktrees and held is not None:
		for d in _forgotten(orca, main):
			if d in bots or d.name in held:  # one of `bots` was tried just now
				continue
			if _empty_or_gone(d):
				remove(d)
			else:
				msg = f"factory cleanup: kept {d.as_posix()}: git no longer lists it, but its folder still holds files"
				print(msg, file=err)
				ctx.log_error(msg)
	return 1 if failed else 0
