"""`factory start <station> [<key>:<at>]`: the one command a station run opens with.

Bots run from their home (~/.orca/bots/<name>), not inside the repo. `start` makes a clean Orca workspace from
origin/<base branch> for this run (`orca worktree create`, so it shows under the bot in Orca's sidebar) and prints
`WORKTREE=<path>`, then the brief (brief.py). An Orca error stops the run: the factory always runs under Orca.
Everything else it says goes to stderr, so a caller that captures stdout gets only those. <key>:<at> is the value of the
prompt's "Lease: ..." line when the scheduler dispatched the run; `start` marks that lease started and names
the workspace in it.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import TextIO

from . import brief, cleanup, host, lease
from .context import Context
from .errors import Die
from .orca import Orca

_STATION = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


def run_name(station: str, now: datetime) -> str:
	"""The folder name of a run's workspace."""
	return f"bot-{station}-{now:%Y%m%dT%H%M%S}"


def station_of(name: str) -> str:
	"""The station whose run made the workspace folder `name` (the inverse of run_name), or "" for any other folder."""
	m = re.match(r"bot-(.+)-\d{8}T\d{6}$", name)
	return m[1] if m else ""


def _comment(station: str) -> str:
	"""The workspace's Orca comment: the station, and the Orca session id of the chat running it (ORCA_AGENT_SESSION_ID), which
	`orca agent show <id>` resolves to that chat. Orca has no link from a workspace to the chat that made it (#68)."""
	session = os.environ.get(lease.SESSION_ENV, "")
	return f"{station} run" + (f" · orca_session_id:{session}" if session else "")


def start(ctx: Context, station: str, token: str | None = None, *, out: TextIO | None = None,
		err: TextIO | None = None, now: datetime | None = None, orca: Orca | None = None) -> Path:
	"""Make this run's workspace, write WORKTREE=<path> and the brief to `out`, and return the path."""
	out, err = out or sys.stdout, err or sys.stderr
	if not _STATION.match(station):
		raise Die(f"invalid station: {station}")
	main, base = ctx.cfg.get("FACTORY_MAIN_CHECKOUT"), ctx.cfg.get("FACTORY_BASE")
	if not main or not base:
		raise Die("FACTORY_MAIN_CHECKOUT and FACTORY_BASE must be set in factory/config.sh")
	main = Path(host.native_path(main))
	orca = orca or Orca()

	def mark_lease(ws: str) -> None:
		try:
			lease.start(ctx.state_dir, lease.Token.parse(token), session=os.environ.get(lease.SESSION_ENV, ""), ws=ws)
		except (lease.BadToken, OSError) as e:
			print(f"factory: warning: could not mark lease {token} started: {e}", file=err)

	name = run_name(station, now or datetime.now())
	if token:
		mark_lease(name)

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
			name=name, comment=_comment(station))
	except subprocess.TimeoutExpired as e:  # logged: Die is not, and the Medic should see a hung Orca
		msg = f"orca worktree create timed out after {e.timeout:g}s"
		ctx.log_error(f"factory start: {msg}")
		raise Die(msg) from None
	if not path:
		raise Die(f"orca worktree create failed: {why}")
	worktree = Path(host.native_path(path))
	if token and worktree.name != name:
		mark_lease(worktree.name)

	out.write(f"WORKTREE={worktree.as_posix()}\n")
	out.flush()
	out.write(brief.build(worktree / "factory", station))
	out.flush()
	return worktree
