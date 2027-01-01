"""claim <lane>: the builder takes work. Prints MODE=new|rework, ISSUE, PR and BRANCH. Work sent back comes first.

The WIP check and the move to `building` run under one lock per lane, or several runs at once would all see "room left".
`host.lock` is a kernel lock the operating system drops when the process dies, so a crash leaves nothing stale; it waits
up to 30 seconds.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone

from factory import host, runlog
from factory.context import Context
from factory.errors import Die
from factory.ports import Forge, Refused, Tracker, Unverified, branch_item

from . import lane as lanes
from . import ws
from .next_pr import in_queue_order


@dataclass(frozen=True)
class Claim:
	mode: str    # new | rework
	issue: str
	pr: str
	branch: str

	def lines(self) -> list[str]:
		if self.mode == "rework":
			return ["MODE=rework", f"PR={self.pr}", f"ISSUE={self.issue}", f"BRANCH={self.branch}"]
		return ["MODE=new", f"ISSUE={self.issue}", f"PR={self.pr}", f"BRANCH={self.branch}"]


def slug(title: str, issue: str) -> str:
	"""A branch-name tail from the title: ASCII letters and digits, dashes between, at most 40 characters."""
	s = re.sub(r"[^A-Za-z0-9]+", "-", title).lower().strip("-")[:40]
	return s or f"issue-{issue}"


def _ref(id: str) -> str:
	return f"#{id}"


def claim(ctx: Context, tracker: Tracker, forge: Forge, lane: str) -> Claim:
	"""Take the lane's next piece of work, or raise Die: the review queue or the WIP limit is full, or nothing is ready and
	unblocked."""
	station = f"builder-{lane}"
	with host.lock(ctx.state_dir / f"claim-{lane}.lock", 30) as held:
		if not held:
			raise Die(f"another claim for lane {lane} still holds the lock after 30 seconds")
		sent_back = in_queue_order(ctx, station, tracker, lanes.rework(forge, lane))
		if sent_back:
			pr = sent_back[0]
			try:
				forge.set_stage(pr.id, "building")
			except (Unverified, Refused):  # still in rework: the next claim takes it again
				pass
			runlog.append(ctx, station, f"pr#{pr.id}", "claimed-rework")
			return Claim("rework", branch_item(pr.branch) or pr.item or "", pr.id, pr.branch)

		waiting = lanes.review_full(ctx, forge)
		if waiting is not None:
			runlog.append(ctx, station, "-", "review-full", "0", f"review={waiting}")
			raise Die(f"review queue full ({waiting} at review): no new issue for lane {lane}")

		limit = lanes.wip_limit(ctx, lane)
		building = len(lanes.building(tracker, lane))
		if building >= limit:
			runlog.append(ctx, station, "-", "wip-full", "0", f"building={building}")
			raise Die(f"WIP full ({building}/{limit}) for lane {lane}")

		chosen, unknown = None, []
		for item in lanes.ready(ctx, tracker, lane):
			try:
				waits = tracker.open_dependencies(item.id)
			except Unverified:
				unknown.append(_ref(item.id))
				runlog.append(ctx, station, f"issue#{item.id}", "deps-error", "0", "could not read dependencies")
				continue
			if not waits:
				chosen = item
				break
			runlog.append(ctx, station, f"issue#{item.id}", "skipped-deps", "0", f"waiting for {','.join(_ref(d) for d in waits)}")
		if chosen is None:
			raise Die(f"no work for lane {lane}" + (f" (could not verify the dependencies of {' '.join(unknown)})" if unknown else ""))

		label = f"builder:{lane}"
		others = [f for f in chosen.flags if f.startswith("builder:") and f != label]
		if others or label not in chosen.flags:  # before the stage: the WIP limit and recovery find a building issue by it
			tracker.set_flags(chosen.id, add=[label], remove=others)
		tracker.set_stage(chosen.id, "building")
		try:
			tracker.assign_owner(chosen.id)
		except (Unverified, Refused):
			pass
		tracker.comment(chosen.id, f"🔨 Builder·{lane} claimed this at {datetime.now(timezone.utc):%Y-%m-%dT%H:%M:%SZ}.")
		runlog.append(ctx, station, f"issue#{chosen.id}", "claimed")
		return Claim("new", chosen.id, "", f"factory/{chosen.id}-{slug(chosen.title, chosen.id)}")


def run(ctx: Context, tracker: Tracker, forge: Forge, args: list[str]) -> int:
	got = claim(ctx, tracker, forge, lanes.check(args[0] if len(args) == 1 else ""))
	print("\n".join(got.lines()), flush=True)  # before the label: a slow Orca must not hold back the claim
	ws.show(ctx, tracker, forge, "building", got.issue, got.pr)
	return 0
