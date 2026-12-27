"""`factory start <station> [<key>:<at>]`: the one command a station run opens with.

Bots run from their home (~/.orca/bots/<name>), not inside the repo. `start` makes a clean Orca workspace from
origin/<base branch> for this run (`orca worktree create`, so it shows under the bot in Orca's sidebar) and prints
`WORKTREE=<path>`, then the brief (brief.py). An Orca error stops the run: the factory always runs under Orca.
Everything else it says goes to stderr, so a caller that captures stdout gets only those. <key>:<at> is the value of the
prompt's "Lease: ..." line when the scheduler dispatched the run. It is a condition for starting (#167): when the station's
lease is not that run's, `start` stops before it touches anything, because another run has the station or will get it.
When it is, `start` marks it started and names the workspace in it.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import TextIO

from . import brief, cleanup, host, lease, runlog
from .context import Context
from .errors import Die
from .orca import Orca

_STATION = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


def _dir_bytes(p: Path) -> int:
	"""Size of the files under `p`, links not followed."""
	total, todo = 0, [str(p)]
	while todo:
		try:
			entries = list(os.scandir(todo.pop()))
		except OSError:
			continue
		for e in entries:
			if e.is_dir(follow_symlinks=False) and not host.is_link(e.path):
				todo.append(e.path)
			elif e.is_file(follow_symlinks=False):
				total += e.stat(follow_symlinks=False).st_size
	return total


def _building(shared: Path) -> bool:
	"""True when a build is running in the shared folder. Cargo holds an exclusive lock on its `.cargo*lock` file for the
	whole build (flock, LockFileEx on Windows), so a lock we cannot take means another run is building. A file we cannot
	even open counts as held."""
	for f in [*shared.glob(".cargo*lock"), *shared.glob("*/.cargo*lock")]:
		try:
			with host.lock(f) as got:
				if not got:
					return True
		except OSError:
			return True
	return False


def _share_build_folder(ctx: Context, main: Path, station: str, worktree: Path, err: TextIO) -> None:
	"""Optional shared build folder (config.sh FACTORY_SHARED_TARGET, e.g. "target" for Rust): the worktree's <name> is a
	link to the station's shared folder, so the next run reuses the last build and a removed worktree leaves nothing big
	behind. Parallel runs of one station queue on the build tool's own lock. The project's .gitignore must list `/<name>`
	(no trailing /). Over FACTORY_TARGET_MAX_GB the shared folder is wiped for a fresh build, unless a build holds its lock."""
	name = ctx.cfg.get("FACTORY_SHARED_TARGET")
	if not name:
		return
	shared = cleanup.worktrees_dir(main) / ".targets" / station
	shared.mkdir(parents=True, exist_ok=True)
	max_gb = ctx.cfg.int("FACTORY_TARGET_MAX_GB", 12)
	if _dir_bytes(shared) > max_gb * 1024 ** 3 and not _building(shared):
		host.remove_tree(shared)
		shared.mkdir(parents=True)
		print(f"factory: shared build folder {shared.as_posix()} was over {max_gb}G, wiped", file=err)
	host.link_dir(shared, worktree / name)


def run_name(station: str, now: datetime) -> str:
	"""The folder name of a run's workspace."""
	return f"bot-{station}-{now:%Y%m%dT%H%M%S}"


def station_of(name: str) -> str:
	"""The station whose run made the workspace folder `name` (the inverse of run_name), or "" for any other folder."""
	m = re.match(r"bot-(.+)-\d{8}T\d{6}$", name)
	return m[1] if m else ""


def _stop_without_lease(ctx: Context, station: str, tok: lease.Token) -> None:
	"""Stop a run whose lease is not the station's current one, and leave that lease alone. The message says what to do next,
	because RUN.md is part of the brief this run never gets."""
	d = lease.read(ctx.state_dir, tok.key)
	if d:
		why = f"it belongs to the run {tok.key}:{d['at']}"
	else:
		why = "its file cannot be read" if lease.path(ctx.state_dir, tok.key).exists() else "it is gone"
	runlog.append(ctx, station, tok.key, "lease-lost", note=f"{tok}: {why}")
	raise Die(f"lease {tok} is not the station's current one: {why}. End now with NO_REPLY; do not run it again without the lease")


def start(ctx: Context, station: str, token: str | None = None, *, out: TextIO | None = None,
		err: TextIO | None = None, now: datetime | None = None, orca: Orca | None = None) -> Path:
	"""Make this run's workspace, write WORKTREE=<path> and the brief to `out`, and return the path."""
	out, err = out or sys.stdout, err or sys.stderr
	if not _STATION.match(station):
		raise Die(f"invalid station: {station}")
	main, base = ctx.cfg.get("FACTORY_MAIN_CHECKOUT"), ctx.cfg.get("FACTORY_BASE")
	if not main or not base:
		raise Die("FACTORY_MAIN_CHECKOUT and FACTORY_BASE must be set in factory/config.sh")
	try:
		tok = None if token is None else lease.Token.parse(token)
	except lease.BadToken:
		raise Die(f"the lease must look like <key>:<number>, not '{token}': pass the prompt's value unchanged, never leave it out") from None
	main = Path(host.native_path(main))
	orca = orca or Orca()

	def mark_lease(ws: str) -> bool:
		"""False when the lease is not this run's. A mark that cannot be written only warns: the lease still holds the station."""
		try:
			return lease.start(ctx.state_dir, tok, session=os.environ.get(lease.SESSION_ENV, ""), ws=ws)
		except OSError as e:
			print(f"factory: warning: could not mark lease {tok} started: {e}", file=err)
			return True

	name = run_name(station, now or datetime.now())
	if tok and not mark_lease(name):
		_stop_without_lease(ctx, station, tok)

	# Clean old worktrees before the fetch (a full disk breaks the fetch too). A failed cleanup warns and goes on: it must
	# not fail the run, so any error stops here, not only the one it reports through its exit code.
	try:
		cleanup_failed = cleanup.run(ctx, [], out=err, err=err, orca=orca) != 0
		why = "a worktree could not be removed"
	except Exception as e:
		cleanup_failed, why = True, f"{type(e).__name__}: {e}"
	if cleanup_failed:
		print(f"factory: warning: cleanup failed, skipping ({why})", file=err)
		ctx.log_error(f"factory start: cleanup failed ({why})")

	host.git(main, "fetch", "-q", "origin", check=True)
	try:
		path, why = orca.create_worktree(repo=main.as_posix(), base=f"origin/{base}",
			name=name, comment=f"{station} run")
	except subprocess.TimeoutExpired as e:  # logged: Die is not, and the Medic should see a hung Orca
		msg = f"orca worktree create timed out after {e.timeout:g}s"
		ctx.log_error(f"factory start: {msg}")
		raise Die(msg) from None
	if not path:
		raise Die(f"orca worktree create failed: {why}")
	worktree = Path(host.native_path(path))
	if tok and worktree.name != name:
		mark_lease(worktree.name)
	_share_build_folder(ctx, main, station, worktree, err)

	out.write(f"WORKTREE={worktree.as_posix()}\n")
	out.flush()
	out.write(brief.build(worktree / "factory", station))
	out.flush()
	return worktree
