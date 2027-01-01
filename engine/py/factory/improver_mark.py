"""improver-mark [begin]: the Improver's mark. `begin` records the run's start time. Without it, at the end of the run, that
start time becomes `improver-last`, whether or not the run opened an issue. No start time (another run closed it first, or
`begin` was skipped) keeps the old mark: at worst one more run wakes up. Using the start time means events during the run
still trigger `has-improve` next time."""
from __future__ import annotations

import os
from datetime import datetime

from . import clock, host
from .context import Context
from .errors import Usage


def run(ctx: Context, args: list[str], now: datetime | None = None) -> int:
	if args not in ([], ["begin"]):
		raise Usage("improver-mark [begin]")
	start, last = ctx.state_dir / "improver-start", ctx.state_dir / "improver-last"
	if args:
		host.write_atomic(start, clock.stamp(now) + "\n")
		return 0
	try:
		host.retry_held(lambda: os.replace(start, last))
	except FileNotFoundError:
		pass
	return 0
