"""has-medic: the Medic's precheck. Exit 0 when, since the Medic's last run (`medic-last`, else the epoch), there is a
blocked merge, a failed release, a failed script station, a Nhịp lease released for passing its TTL, for a run that never
started or for one that ended without releasing it, or a new line in `nhip/error.log`; else exit 1. It reads the run log and that file, no tracker."""
from __future__ import annotations

import re

from factory import access, clock, owed, runlog
from factory.context import Context
from factory.errors import Usage

TIME = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T")  # `factory tick` starts each error line with its time


def needs_medic(station: str, result: str) -> bool:
	return ((station == "shipper" and result.startswith("blocked")) or (station == "release" and result == "fail")
		or (station == "nhip" and result in ("failed", "lease-ttl", "lease-unstarted", "lease-ended")))


def last_run(ctx: Context) -> str:
	try:
		return (ctx.state_dir / "medic-last").read_text(encoding="utf-8").strip() or clock.EPOCH
	except FileNotFoundError:
		return clock.EPOCH


def new_errors(ctx: Context, since: str) -> int:
	"""Lines of the tick's error log newer than `since`. A line without a leading time never counts: it would look new forever.
	Nor does an owed flag's: the alarm run it started raises the flag. Nor lost access to GitHub: only the owner can fix it."""
	try:
		text = (ctx.state_dir / "nhip" / "error.log").read_text(encoding="utf-8", errors="replace")
	except FileNotFoundError:  # the Nhịp never failed
		return 0
	return sum(1 for line in text.splitlines() if TIME.match(line) and line.split()[0] > since
		and owed.ALARM not in line and access.ALARM not in line)


def run(ctx: Context, args: list[str]) -> int:
	if args:
		raise Usage("has-medic")
	since = last_run(ctx)
	runs = sum(1 for r in runlog.read(ctx)
		if str(r.get("time", "")) > since and needs_medic(str(r.get("station") or ""), str(r.get("result") or "")))
	return 0 if runs + new_errors(ctx, since) else 1
