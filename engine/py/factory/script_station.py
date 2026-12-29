"""A script station (chain `script:-` in stations.tsv, #163): a station that is one `factory` command, with no model, chat
or workspace.

The tick writes the station's lease and starts `factory run-script` (`start`), which outlives the tick. That process runs the
command as its child, so it sees the exit code and enforces the time limit; it logs a failure as `nhip <key> failed`, which
wakes the Medic, and releases the lease. While it lives it holds the lock <state>/nhip/<key>.run.lock. The operating
system drops a dead process's lock, so a lease whose lock is free belongs to a run that died (`died`, asked by the tick).
The command's output goes to <state>/nhip/<key>.log.
"""
from __future__ import annotations

import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from . import host, lease, runlog
from .context import Context
from .errors import Die, Usage

# Orca's precheck (src/main/automations/dispatch/precheck-runner.ts in github.com/stablyai/orca, v1.4.312) ends when nobody
# holds its output pipes any more, and on a timeout kills its process group: so the run gets no handle of the tick's and, on
# POSIX, a session of its own. CREATE_NO_WINDOW gives it a hidden console, which git, gh and powershell inherit; with no
# console at all (DETACHED_PROCESS) each of them would open a window.
_DETACHED: dict[str, Any]
if host.WINDOWS:
	_DETACHED = {"creationflags": subprocess.CREATE_NO_WINDOW}
else:
	_DETACHED = {"start_new_session": True}

KILL_WAIT = 60  # seconds a killed command has to end
STOP_ENV = "FACTORY_STOP_AT"  # tells the command when its time is up: epoch seconds


def _factory(ctx: Context, *words: str) -> list[str]:
	return [sys.executable, "-I", str(ctx.factory_dir / "py" / "run.py"), *words]


def _log(ctx: Context, key: str) -> Path:
	return ctx.state_dir / "nhip" / f"{key}.log"


def _lock(state_dir: Path, key: str) -> Path:
	return state_dir / "nhip" / f"{key}.run.lock"


def start(ctx: Context, tok: lease.Token, minutes: int, words: list[str]) -> subprocess.Popen:
	"""Start `factory <words>` in the background for the lease `tok`, stopped after `minutes`. OSError when it cannot start."""
	with open(_log(ctx, tok.key), "ab") as out:
		return subprocess.Popen(_factory(ctx, "run-script", str(tok), str(minutes), *words), stdin=subprocess.DEVNULL,
			stdout=out, stderr=out, cwd=Path.home(), **_DETACHED)


def died(state_dir: Path, tok: lease.Token) -> bool:
	"""True, and the lease is released, when the run of `tok` ended without releasing it."""
	with host.lock(_lock(state_dir, tok.key)) as free:
		return free and lease.done(state_dir, tok)


def _last_line(log: Path, start: int) -> str:
	with open(log, "rb") as f:
		f.seek(start)
		lines = f.read().decode("utf-8", "replace").split("\n")
	return next((x.strip()[:300] for x in reversed(lines) if x.strip()), "no output")


def _supervise(ctx: Context, key: str, minutes: int, words: list[str]) -> str:
	"""Run the command to its end; "" when it exited 0, else what went wrong."""
	command, log = f"factory {' '.join(words)}", _log(ctx, key)
	with open(log, "ab") as out:
		out.write(f"--- {datetime.now(timezone.utc):%Y-%m-%dT%H:%M:%SZ} {command}\n".encode())
		out.flush()
		begin = os.fstat(out.fileno()).st_size
		p = subprocess.Popen(_factory(ctx, *words), stdin=subprocess.DEVNULL, stdout=out, stderr=out,
			start_new_session=not host.WINDOWS, env={**os.environ, STOP_ENV: str(int(time.time()) + minutes * 60)})
		try:
			code = p.wait(minutes * 60)
		except subprocess.TimeoutExpired:
			host.kill_tree(p.pid)
			try:
				p.wait(KILL_WAIT)
				end = "was stopped"
			except subprocess.TimeoutExpired:
				end = "could not be stopped"
			return f"{command} ran past its limit of {minutes} minutes and {end}"
	return f"{command} exited {code}: {_last_line(log, begin)}" if code else ""


def run(ctx: Context, find_command: Callable[[str], object], args: list[str]) -> int:
	"""run-script <key>:<at> <minutes> <command> [arguments]: what `start` starts."""
	if len(args) < 3 or not args[1].isdigit():
		raise Usage("run-script <key>:<at> <minutes> <command> [arguments]")
	try:
		tok = lease.Token.parse(args[0])
	except lease.BadToken as e:
		raise Die(str(e)) from e
	minutes, words = int(args[1]), args[2:]
	with host.lock(_lock(ctx.state_dir, tok.key), 5) as held:
		if not held or not lease.start(ctx.state_dir, tok):  # another run has the station, or the tick gave this one up
			raise Die(f"{tok} no longer holds its station, nothing run")
		try:
			if find_command(words[0]) is None:
				why = f"could not start: {words[0]} is not a factory command"
			else:
				why = _supervise(ctx, tok.key, minutes, words)
		except Exception as e:  # the last process that can tell: whatever stopped it goes in the run log
			why = f"factory {' '.join(words)} could not be run: {type(e).__name__}: {e}"
		try:
			if why:
				runlog.append(ctx, "nhip", tok.key, "failed", "0", why)
		finally:
			lease.done(ctx.state_dir, tok)
	return 1 if why else 0
