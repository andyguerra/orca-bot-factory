"""has-work <lane>: the builder's precheck. Exit 0 when the lane has work (a PR sent back, or room under its WIP limit and in
the review queue and a ready issue with no open dependency), else exit 1. With work it prints the next job, `rework` or `new`,
in claim's order; the scheduler picks the run's effort by that word (#155). It first sends PRs whose builder is gone back to
rework, and with the WIP limit full it recovers issues whose builder is gone (recover.py), which can free the room."""
from __future__ import annotations

import sys

from factory import host
from factory.context import Context
from factory.ports import Forge, Tracker, Unverified

from . import lane as lanes
from . import recover


def run(ctx: Context, tracker: Tracker, forge: Forge, args: list[str]) -> int:
	lane = lanes.check(args[0] if len(args) == 1 else "")
	host.git(ctx.repo_root, "fetch", "-q", "origin")  # best effort: the builder's branch starts from a fresh origin
	recover.recover_rework(ctx, tracker, forge, lane)
	if lanes.rework(forge, lane):
		print("rework")
		return 0
	limit = lanes.wip_limit(ctx, lane)
	building = lanes.building(tracker, lane)
	if len(building) >= limit and not (recover.recover(ctx, tracker, forge, lane, building)
			and len(lanes.building(tracker, lane)) < limit):
		return 1
	if lanes.review_full(ctx, forge) is not None:  # after the recovery, which must not wait for the queue to drain
		return 1
	for item in lanes.ready(ctx, tracker, lane):
		try:
			waits = tracker.open_dependencies(item.id)
		except Unverified as e:  # this issue waits for a later run
			print(f"factory: {e}", file=sys.stderr)
			continue
		if not waits:
			print("new")
			return 0
	return 1
