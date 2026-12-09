"""`factory cleanup`: removes bot-* worktrees. Two ways to call it:
  factory cleanup <worktree>...   at the end of each run (RUN.md step 5): remove the finished run's worktree now.
  factory cleanup                 at the start of each run (`factory start`): sweep every bot-* older than
                                  FACTORY_WT_MAX_AGE_HOURS hours, a safety net for runs that died midway or skipped step 5.
Only a clean worktree (no uncommitted changes) whose HEAD is already on a remote branch is removed, and a sweep never
removes the worktree it runs in. A worktree that must stay (dirty or unpushed) still loses its build folder
(FACTORY_SHARED_TARGET, default `target/`) so the disk does not fill. With FACTORY_SHARED_TARGET set, `factory start` makes
that folder a link (symlink, or a junction on Windows) to the station's shared build folder. Removing a worktree removes
the link and never what it points at: git for Windows stops at a junction and leaves it behind, and a delete that followed
one would wipe the shared build, so every link goes first (host.drop_links).
"""
from __future__ import annotations

import sys
import time
from pathlib import Path
from typing import TextIO

from . import host
from .context import Context
from .errors import Die


def main_checkout(ctx: Context) -> Path:
	"""The checkout whose worktrees to clean: FACTORY_CLEANUP_MAIN (for tests), else FACTORY_MAIN_CHECKOUT."""
	main = ctx.cfg.get("FACTORY_CLEANUP_MAIN") or ctx.cfg.get("FACTORY_MAIN_CHECKOUT")
	if not main:
		raise Die("FACTORY_MAIN_CHECKOUT is not set in factory/config.sh")
	return Path(host.native_path(main))


def worktrees_dir(main: Path) -> Path:
	"""Where the main checkout's run worktrees live: <main>-wt, next to it."""
	return main.with_name(main.name + "-wt")


def _keep_reason(d: Path) -> str:
	"""Why this worktree must stay; empty when it can go."""
	status = host.git(d, "status", "--porcelain")
	if status.returncode != 0:
		return "not a git worktree"
	if status.stdout.strip():
		return "uncommitted changes"
	pushed = host.git(d, "branch", "-r", "--contains", "HEAD")
	return "" if pushed.returncode == 0 and pushed.stdout.strip() else "HEAD not pushed to a remote"


def _remove_worktree(main: Path, d: Path) -> bool:
	"""True when `d` is gone. Links first (see the module docstring), then git, then whatever git left."""
	host.drop_links(d)
	removed = host.git(main, "worktree", "remove", "--force", str(d))
	if removed.returncode != 0:
		return not d.exists()
	if d.exists():  # git for Windows can leave an empty folder behind
		try:
			host.remove_tree(d)
		except OSError:
			return False
	return True


def run(ctx: Context, worktrees: list[str], *, main: Path | None = None, here: Path | None = None,
		hours: int | None = None, out: TextIO | None = None, err: TextIO | None = None) -> int:
	"""Clean the given worktrees, or sweep when none are given. Returns the exit code: 1 when a worktree that should
	have gone could not be removed (logged to errors.log for the Medic, and the rest still go), else 0."""
	out, err = out or sys.stdout, err or sys.stderr
	main = main or main_checkout(ctx)
	here = (here or Path.cwd()).resolve()
	hours = ctx.cfg.int("FACTORY_WT_MAX_AGE_HOURS", 3) if hours is None else hours
	build = ctx.cfg.get("FACTORY_SHARED_TARGET") or "target"
	wt = worktrees_dir(main)
	failed = False

	def clean_one(d: Path) -> None:
		nonlocal failed
		why = _keep_reason(d)
		if why:
			link = d / build
			try:
				if link.is_symlink() or link.exists():
					host.remove_tree(link)
					print(f"kept {d.as_posix()} ({why}), removed {build}/", file=out)
			except OSError as e:
				print(f"kept {d.as_posix()} ({why}), could not remove {build}/: {e}", file=err)
			return
		if _remove_worktree(main, d):
			print(f"removed {d.as_posix()}", file=out)
		elif d.exists():  # still there (e.g. locked): log it for the Medic, go on with the next
			msg = f"factory cleanup: could not remove {d.as_posix()}"
			print(msg, file=err)
			ctx.log_error(msg)
			failed = True

	if worktrees:
		for arg in worktrees:
			try:
				d = Path(host.native_path(arg)).resolve(strict=True)
			except OSError:
				continue
			if d.parent == wt.resolve() and d.name.startswith("bot-"):
				clean_one(d)
			else:
				print(f"skipping {d.as_posix()}: not a bot-* worktree", file=err)
	elif wt.is_dir():
		cutoff = time.time() - hours * 3600
		for d in sorted(wt.glob("bot-*")):
			try:
				d = d.resolve(strict=True)
				if not d.is_dir() or here == d or d in here.parents or d.stat().st_mtime > cutoff:
					continue
			except OSError:  # another run just removed it
				continue
			clean_one(d)
	host.git(main, "worktree", "prune")
	return 1 if failed else 0
