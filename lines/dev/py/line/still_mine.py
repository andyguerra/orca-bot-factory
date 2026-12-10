"""still-mine <pr> <stage> <station>: the Review and QA stations call it before each heavy step (build, run the app, export,
real use) and when a run resumes after a pause. While the PR is still at the station's stage it exits 0 and prints nothing.
Once it is not, it logs `stale`, says why and exits 1. When the stage cannot be read (signed out, no network) it exits 2
without logging: an ordinary error, not a stale run."""
from __future__ import annotations

import sys

from factory import runlog
from factory.context import Context
from factory.errors import Die, Usage
from factory.ports import ChangeId, Forge, Tracker, Unverified


def run(ctx: Context, tracker: Tracker, forge: Forge, args: list[str]) -> int:
	if len(args) != 3:
		raise Usage("still-mine <pr> <stage> <station>")
	pr, want, station = args
	try:
		have = forge.get(ChangeId(pr)).stages
	except Unverified as e:
		print(f"factory: could not read the stage of PR #{pr}: {e}", file=sys.stderr)
		return 2
	if want in have:
		return 0
	cur = ",".join(sorted(have))
	runlog.append(ctx, station, f"pr#{pr}", "stale", "0", f"PR is at '{cur}', no longer {want} (before a heavy step)")
	raise Die(f"PR #{pr} is at '{cur or 'no stage'}', no longer {want}: stopping this run, skipping the heavy step.")
