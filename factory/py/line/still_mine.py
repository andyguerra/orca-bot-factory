"""still-mine <pr> <stage> <station>: the Review and QA stations call it before each heavy step (build, run the app, export,
real use) and when a run resumes after a pause. While the PR is still at the station's stage it exits 0 and prints nothing.
Once it is not, it logs `stale`, says why and exits 1. When the stage cannot be read (signed out, no network) it exits 2
without logging: an ordinary error, not a stale run. For QA a PR waiting at `needs-human` for the mouse counts as at `qa`
once the owner lent it (`qa:mouse-ok`) or this run holds the mouse for it. A QA run told to stop gives the mouse back if it
holds it for this PR; when the stage cannot be read it keeps it.

A run whose station's lease another run holds now is told to stop first, whatever the PR's stage (`require_lease`, #229)."""
from __future__ import annotations

import os
import sys

from factory import lease, runlog
from factory.context import Context
from factory.errors import Die, Usage
from factory.ports import ChangeId, Forge, Tracker, Unverified

from . import mouse
from .mouse import mouse_ready, waits_for_mouse


def require_lease(ctx: Context, station: str, pr: str) -> None:
	"""Stop a run whose station was given to another run: log `lease-lost`, give back the mouse it holds, and raise Die."""
	lost = lease.lost(ctx.state_dir, os.environ.get(lease.SESSION_ENV, ""))
	if lost is None:
		return
	mouse.give_back(ctx, pr)
	runlog.append(ctx, station, f"pr#{pr}", "lease-lost", "", f"started with lease {lost}, another run holds the station now")
	raise Die(f"this run started with lease {lost}, and another run holds that station now. "
		f"Nothing written to PR #{pr}; end this run with NO_REPLY.")


def run(ctx: Context, tracker: Tracker, forge: Forge, args: list[str]) -> int:
	if len(args) != 3:
		raise Usage("still-mine <pr> <stage> <station>")
	pr, want, station = args
	require_lease(ctx, station, pr)
	try:
		change = forge.get(ChangeId(pr))
	except Unverified as e:
		print(f"factory: could not read the stage of PR #{pr}: {e}", file=sys.stderr)
		return 2
	have = change.stages
	if want in have:
		return 0
	if want == "qa" and waits_for_mouse(change) and (mouse_ready(change) or mouse.holds(ctx, pr)):
		return 0  # a mouse loan: the PR is at needs-human until QA's verdict (#97)
	if want == "qa":
		mouse.give_back(ctx, pr)
	cur = ",".join(sorted(have))
	runlog.append(ctx, station, f"pr#{pr}", "stale", "0", f"PR is at '{cur}', no longer {want} (before a heavy step)")
	raise Die(f"PR #{pr} is at '{cur or 'no stage'}', no longer {want}: stopping this run, skipping the heavy step.")
