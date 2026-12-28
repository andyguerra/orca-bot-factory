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

Workers: a worktree that stays keeps its workers. A worker's workspace goes only once Orca shows its agent finished;
until then it and every workspace above it stay. A worker that stays keeps its build folder too: its agent may be using it.
"""
from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path
from typing import TextIO

from . import host, lease
from .context import Context
from .errors import Die
from .orca import Orca


def main_checkout(ctx: Context) -> Path:
	"""The checkout whose worktrees to clean: FACTORY_CLEANUP_MAIN (for tests), else FACTORY_MAIN_CHECKOUT."""
	main = ctx.cfg.get("FACTORY_CLEANUP_MAIN") or ctx.cfg.get("FACTORY_MAIN_CHECKOUT")
	if not main:
		raise Die("FACTORY_MAIN_CHECKOUT is not set in factory/config.sh")
	return Path(host.native_path(main))


def worktrees_dir(main: Path) -> Path:
	"""<main>-wt, next to the main checkout: the stations' shared build folders (.targets), and older runs' worktrees."""
	return main.with_name(main.name + "-wt")


def bot_worktrees(main: Path) -> list[Path]:
	"""The main checkout's bot-* worktrees, wherever they are: Orca makes them in its own workspace folder, older runs
	made them in <main>-wt."""
	found = []
	for line in host.git(main, "worktree", "list", "--porcelain").stdout.splitlines():
		if line.startswith("worktree "):
			try:
				d = Path(host.native_path(line[len("worktree "):])).resolve(strict=True)
			except OSError:  # gone from disk, left for the prune
				continue
			if d.name.startswith("bot-"):
				found.append(d)
	return found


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


def _remove_worktree(orca: Orca, d: Path) -> str:
	""""" when `d` is gone, else why not. Links first (see the module docstring), then Orca, then whatever git left."""
	host.drop_links(d)
	why = orca.remove_worktree(f"path:{d.as_posix()}")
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
		hours: int | None = None, out: TextIO | None = None, err: TextIO | None = None, orca: Orca | None = None) -> int:
	"""Clean the given worktrees, or sweep when none are given. Returns the exit code: 1 when a worktree that should
	have gone could not be removed (logged to errors.log for the Medic, and the rest still go), else 0."""
	out, err = out or sys.stdout, err or sys.stderr
	orca = orca or Orca()
	main = main or main_checkout(ctx)
	here = (here or Path.cwd()).resolve()
	hours = ctx.cfg.int("FACTORY_WT_MAX_AGE_HOURS", 3) if hours is None else hours
	build = ctx.cfg.get("FACTORY_SHARED_TARGET") or "target"
	bots = bot_worktrees(main)
	failed = False

	def clean_one(d: Path, worker: bool = False) -> bool:
		"""Remove `d` and the workers under it that can go. True when a worker's agent there or under it has not finished:
		that keeps every workspace above it too, as the run is not over."""
		nonlocal failed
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
		why = _remove_worktree(orca, d)
		if not why:
			print(f"removed {d.as_posix()}", file=out)
		else:  # still there (e.g. locked): log it for the Medic, go on with the next
			msg = f"factory cleanup: could not remove {d.as_posix()}: {why}"
			print(msg, file=err)
			ctx.log_error(msg)
			failed = True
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
	return 1 if failed else 0
