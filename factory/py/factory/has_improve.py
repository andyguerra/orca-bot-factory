"""has-improve: the Improver's precheck. Exit 0 when there is feedback (an open issue or change labeled factory:feedback)
or a run since the last Improver run ended badly; else exit 1."""
from __future__ import annotations

import re

from . import clock, runlog
from .context import Context
from .errors import Usage
from .ports import Forge, Tracker

FEEDBACK = "factory:feedback"
INCIDENT = re.compile(r"stuck|needs-human|noship|fail|blocked|revert")


def last_run(ctx: Context) -> str:
	"""The time `improver-mark` last recorded, or the epoch when it never did."""
	try:
		return (ctx.state_dir / "improver-last").read_text(encoding="utf-8").strip() or clock.EPOCH
	except FileNotFoundError:
		return clock.EPOCH


def incidents(ctx: Context, since: str) -> int:
	return sum(1 for r in runlog.read(ctx) if str(r.get("time", "")) > since and INCIDENT.search(str(r.get("result") or "")))


def run(ctx: Context, tracker: Tracker, forge: Forge, args: list[str]) -> int:
	if args:
		raise Usage("has-improve")
	if tracker.query(None, [FEEDBACK], trusted_only=False) or forge.query(None, [FEEDBACK]):
		return 0
	return 0 if incidents(ctx, last_run(ctx)) else 1
