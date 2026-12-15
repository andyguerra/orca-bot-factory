"""`factory cleanup`: removes bot-* worktrees through Orca (`orca worktree rm`), so they leave the bot's place on the board,
together with the worker workspaces Orca lists under them (and theirs). Two ways to call it:
  factory cleanup <worktree>...   at the end of each run (RUN.md step 5): remove the finished run's worktree now.
  factory cleanup                 at the start of each run (`factory start`): sweep every bot-* older than
                                  FACTORY_WT_MAX_AGE_HOURS hours, a safety net for runs that died midway or skipped step 5.
Only a clean worktree (no uncommitted changes) whose HEAD is already on a remote branch is removed, each workspace judged
on its own, and a sweep never removes the worktree it runs in. A worktree that must stay (dirty or unpushed) still loses
its build folder (FACTORY_SHARED_TARGET, default `target/`) so the disk does not fill. With FACTORY_SHARED_TARGET set, `factory start` makes
that folder a link (symlink, or a junction on Windows) to the station's shared build folder. Removing a worktree removes
the link and never what it points at: git for Windows stops at a junction and leaves it behind, and a delete that followed
one would wipe the shared build, so every link goes first (host.drop_links).

Workers: a worktree that stays keeps its workers. A worker's workspace goes only once Orca shows its agent finished;
until then it and every workspace above it stay. A worker that stays keeps its build folder too: its agent may be using it.

Helpers (#86): at the end of a run, every other workspace of the repo that the run's bot made (Orca's `botOwner`) goes too,
with a worker's checks, so a helper made outside the run's workspace does not outlive it. Another run's bot-* workspace,
and anything under a workspace, stay. A helper removed with no commits of its own was only reading, and gets a run-log line.
"""
from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path
from typing import TextIO

from . import host, runlog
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


def _git_worktrees(main: Path) -> list[Path]:
	"""The main checkout's worktrees that are on disk."""
	found = []
	for line in host.git(main, "worktree", "list", "--porcelain").stdout.splitlines():
		if line.startswith("worktree "):
			try:
				found.append(Path(host.native_path(line[len("worktree "):])).resolve(strict=True))
			except OSError:  # gone from disk, left for the prune
				continue
	return found


def _bot_worktrees(main: Path) -> list[Path]:
	"""The main checkout's bot-* worktrees, wherever they are: Orca makes them in its own workspace folder, older runs
	made them in <main>-wt."""
	return [d for d in _git_worktrees(main) if d.name.startswith("bot-")]


def _resolved(path: str) -> Path | None:
	try:
		return Path(host.native_path(path)).resolve(strict=True)
	except OSError:
		return None


def _bot_name(bots: Path, bot_id: str) -> str:
	"""The bot's name from the bot.json in its home (~/.orca/bots/<folder>), else its id."""
	for card in bots.glob("*/bot.json"):
		try:
			d = json.loads(card.read_text(encoding="utf-8"))
		except (OSError, ValueError):
			continue
		if isinstance(d, dict) and d.get("id") == bot_id and d.get("name"):
			return str(d["name"])
	return bot_id


def _keep_reason(d: Path) -> str:
	"""Why this worktree must stay; empty when it can go."""
	status = host.git(d, "status", "--porcelain")
	if status.returncode != 0:
		return "not a git worktree"
	if status.stdout.strip():
		return "uncommitted changes"
	pushed = host.git(d, "branch", "-r", "--contains", "HEAD")
	return "" if pushed.returncode == 0 and pushed.stdout.strip() else "HEAD not pushed to a remote"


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
	"""The worker workspaces Orca lists under `d`."""
	paths = []
	for id in (orca.worktree(f"path:{d.as_posix()}") or {}).get("childWorktreeIds") or []:
		child = orca.worktree(f"id:{id}")
		if child and child.get("path"):
			paths.append(Path(host.native_path(child["path"])))
	return paths


def run(ctx: Context, worktrees: list[str], *, main: Path | None = None, here: Path | None = None,
		hours: int | None = None, out: TextIO | None = None, err: TextIO | None = None, orca: Orca | None = None,
		bots: Path | None = None) -> int:
	"""Clean the given worktrees, or sweep when none are given. Returns the exit code: 1 when a worktree that should
	have gone could not be removed (logged to errors.log for the Medic, and the rest still go), else 0."""
	out, err = out or sys.stdout, err or sys.stderr
	orca = orca or Orca()
	main = main or main_checkout(ctx)
	here = (here or Path.cwd()).resolve()
	hours = ctx.cfg.int("FACTORY_WT_MAX_AGE_HOURS", 3) if hours is None else hours
	build = ctx.cfg.get("FACTORY_SHARED_TARGET") or "target"
	bot_wts = _bot_worktrees(main)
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
			running = any([clean_one(child, worker=True) for child in _children(orca, d)])
			why = "a worker under it has not finished" if running else ""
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

	def helpers(run_ws: Path, rows: list[dict], bot_id: str) -> None:
		"""Remove the other workspaces this run's bot made (#86). Only `how: created`: a workspace handed over to the bot
		is the owner's. Another run's bot-* workspace and anything Orca lists under a workspace stay: they go with their
		own run or parent."""
		listed = {r["id"] for r in rows if r.get("id")}
		children = {c for r in rows for c in r.get("childWorktreeIds") or []}
		on_disk = set(_git_worktrees(main))
		m = re.match(r"bot-(.+)-[0-9]{8}T[0-9]{6}$", run_ws.name)  # workspace.py names a run's workspace bot-<station>-<time>
		station = m[1] if m else "cleanup"
		for r in rows:
			owner = r.get("botOwner") or {}
			d = _resolved(str(r.get("path") or ""))
			if (owner.get("botId") != bot_id or owner.get("how") != "created" or r.get("isMainWorktree")
					or r.get("parentWorktreeId") in listed or r.get("id") in children or d is None or d not in on_disk or d.name.startswith("bot-")
					or here == d or d in here.parents):
				continue
			base = str(r.get("baseRef") or f"origin/{ctx.cfg.get('FACTORY_BASE') or 'main'}")
			reading = host.git(d, "merge-base", "--is-ancestor", "HEAD", base).returncode == 0
			clean_one(d, worker=True)
			if reading and not d.exists():
				name = _bot_name(bots or Path.home() / ".orca" / "bots", bot_id)
				runlog.append(ctx, station, d.name, "helper-workspace", note=f"{name} made workspace {d.as_posix()} for a "
					"helper with no commits: a helper that only reads is a subagent (RUN.md)")

	if worktrees:
		rows = orca.list_worktrees(main.as_posix())
		for arg in worktrees:
			try:
				d = Path(host.native_path(arg)).resolve(strict=True)
			except OSError:
				continue
			if d in bot_wts:
				row = next((r for r in rows or [] if _resolved(str(r.get("path") or "")) == d), {})
				bot_id = (row.get("botOwner") or {}).get("botId")
				clean_one(d)
				if bot_id:
					helpers(d, rows or [], bot_id)
			else:
				print(f"skipping {d.as_posix()}: not a bot-* worktree", file=err)
	else:
		cutoff = time.time() - hours * 3600
		for d in sorted(bot_wts):
			try:
				if not d.is_dir() or here == d or d in here.parents or d.stat().st_mtime > cutoff:
					continue
			except OSError:  # another run just removed it
				continue
			clean_one(d)
	host.git(main, "worktree", "prune")
	return 1 if failed else 0
