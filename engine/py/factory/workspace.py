"""`factory start <station> [<key>:<at>]`: the one command a station run opens with.

Bots run from their home (~/.orca/bots/<name>), not inside the repo. `start` makes a clean Orca workspace from
origin/<base branch> for this run (`orca worktree create`, so it shows under the bot in Orca's sidebar) and prints
`WORKTREE=<path>`, then the brief (brief.py). An Orca error stops the run: the factory always runs under Orca.
Everything else it says goes to stderr, so a caller that captures stdout gets only those. <key>:<at> is the value of the
prompt's "Lease: ..." line when the scheduler dispatched the run. It is a condition for starting (#167): when the station's
lease is not that run's, `start` stops before the sweep, the fetch and the workspace, because another run has the station or will get it.
Otherwise `start` marks it started and names the workspace in it. Either way it first records which lease this chat started
with (lease.record_chat).
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import TextIO

from . import brief, cleanup, config, host, lease, runlog, settings, stations
from .context import Context, read_settings
from .errors import Die
from .orca import Orca

_STATION = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


def _stop_lost_lease(ctx: Context, station: str, tok: lease.Token) -> None:
	"""The message says what to do next, because RUN.md is part of the brief this run never gets."""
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
	checkout, base = ctx.cfg.get("FACTORY_MAIN_CHECKOUT"), ctx.cfg.get("FACTORY_BASE")
	try:
		tok = None if token is None else lease.Token.parse(token)
	except lease.BadToken:
		raise Die(f"the lease must look like <key>:<number>, not '{token}': pass the prompt's value unchanged, never leave it out") from None
	main = Path(host.native_path(checkout))
	orca = orca or Orca()

	session = os.environ.get(lease.SESSION_ENV, "")
	if session:
		try:
			lease.record_chat(ctx.state_dir, session, token or "")
		except OSError as e:
			print(f"factory: warning: could not record this chat's lease: {e}", file=err)

	def mark_lease(tok: lease.Token, ws: str) -> bool:
		"""Whether this run holds the lease. A mark that cannot be written only warns: the lease still holds the station."""
		try:
			return lease.start(ctx.state_dir, tok, session=session, ws=ws)
		except OSError as e:
			print(f"factory: warning: could not mark lease {tok} started: {e}", file=err)
			return True

	name = stations.run_name(station, now or datetime.now().astimezone())
	if tok and not mark_lease(tok, name):
		_stop_lost_lease(ctx, station, tok)

	# Clean old worktrees before the fetch (a full disk breaks the fetch too). A failed cleanup warns and goes on: it must
	# not fail the run, so any error stops here, not only the one it reports through its exit code.
	try:
		cleanup_failed = cleanup.run(ctx, [], out=err, err=err, orca=orca) != 0
		why = "a worktree could not be removed"
	except Exception as e:  # noqa: BLE001 see above; the reason is logged
		cleanup_failed, why = True, f"{type(e).__name__}: {e}"
	if cleanup_failed:
		print(f"factory: warning: cleanup failed, skipping ({why})", file=err)
		ctx.log_error(f"factory start: cleanup failed ({why})")

	host.git(main, "fetch", "-q", "origin", check=True)
	after_fetch = read_settings(ctx)
	values, (notes, _) = settings.shell(after_fetch), config.role_notes(after_fetch, station)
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
		mark_lease(tok, worktree.name)

	out.write(f"WORKTREE={worktree.as_posix()}\n")
	out.flush()
	out.write(brief.build(worktree / "factory", station, values, notes))
	out.flush()
	return worktree
