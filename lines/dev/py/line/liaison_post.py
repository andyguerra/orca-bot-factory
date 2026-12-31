"""liaison-post <file>: Jared posts the marketing update, read from a Markdown file, on the liaison thread, then moves the time
mark (`jared-last`) that `liaison-feed` reads `since` from. A failed post leaves the mark where it was."""
from __future__ import annotations

from factory import clock, host, runlog
from factory.context import Context
from factory.errors import Die, Usage
from factory.ports import Forge, Tracker

from .liaison_feed import OWN_COMMENT


def run(ctx: Context, tracker: Tracker, forge: Forge, args: list[str]) -> int:
	if len(args) != 1:
		raise Usage("liaison-post <file>")
	try:
		text = open(args[0], encoding="utf-8").read()
	except OSError as e:
		raise Die(f"cannot read {args[0]}: {e}") from e
	thread = tracker.thread("liaison")
	if thread is None:
		raise Die("no liaison issue: set FACTORY_LIAISON_ISSUE in .factory/config.sh")
	tracker.comment(thread, f"{OWN_COMMENT}\n{text.rstrip(chr(10))}\n")
	host.write_atomic(ctx.state_dir / "jared-last", clock.stamp() + "\n")
	runlog.append(ctx, "jared", f"issue#{thread}", "posted")
	print(f"POSTED issue#{thread}")
	return 0
