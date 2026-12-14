"""has-improve: the Improver's precheck. Exit 0 when there is feedback (an open issue or change labeled factory:feedback)
or a run-log line since the last Improver run whose outcome is an incident (a send-back included); else exit 1."""
from __future__ import annotations

from . import clock, runlog
from .context import Context
from .errors import Usage
from .ports import Forge, Tracker

FEEDBACK = "factory:feedback"
INCIDENTS = {"changes", "failed", "blocked", "needs-human"}  # run-log outcomes (engine/spec/bot-run-log-v1.schema.json)


def last_run(ctx: Context) -> str:
	"""The time `improver-mark` last recorded, or the epoch when it never did."""
	try:
		return (ctx.state_dir / "improver-last").read_text(encoding="utf-8").strip() or clock.EPOCH
	except FileNotFoundError:
		return clock.EPOCH


def incidents(ctx: Context, since: str) -> int:
	return sum(1 for r in runlog.read(ctx) if str(r.get("time", "")) > since and r.get("outcome") in INCIDENTS)


def run(ctx: Context, tracker: Tracker, forge: Forge, args: list[str]) -> int:
	if args:
		raise Usage("has-improve")
	if tracker.query(None, [FEEDBACK], trusted_only=False) or forge.query(None, [FEEDBACK]):
		return 0
	return 0 if incidents(ctx, last_run(ctx)) else 1
