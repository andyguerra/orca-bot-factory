"""has-liaison: Jared's precheck. A newly merged change, new marketing feedback, or a new comment on the liaison thread.
Exit 0: work to do. 1: no work. 2: the feed could not be read (logged to errors.log)."""
from __future__ import annotations

import sys
from datetime import datetime

from factory import clock
from factory.context import Context
from factory.errors import Usage
from factory.ports import Forge, Tracker, Unverified

from . import liaison_feed


def run(ctx: Context, tracker: Tracker, forge: Forge, args: list[str], now: datetime | None = None) -> int:
	if args:
		raise Usage("has-liaison")
	try:
		news = liaison_feed.feed(ctx, tracker, forge, now or clock.now())
	except Unverified as e:
		msg = f"factory: has-liaison: the feed could not be read: {e}"
		print(msg, file=sys.stderr)
		ctx.log_error(msg)
		return 2
	n = len(news["shipped"]) + len(news["marketing_feedback_issues"]) + len(news["marketing_comments_on_liaison_issue"])
	return 0 if n else 1
