"""What a builder lane (opus, sonnet) is waiting on, in the tracker and the forge: `has-work` asks, `claim` takes."""
from __future__ import annotations

import re
from typing import Iterable

from factory.context import Context
from factory.errors import Usage
from factory.ports import Change, Forge, Item, Tracker


def check(lane: str) -> str:
	if not re.fullmatch(r"[a-z][a-z0-9]*", lane):
		raise Usage("<lane> is opus or sonnet")
	return lane


def wip_limit(ctx: Context, lane: str) -> int:
	return ctx.cfg.int(f"FACTORY_WIP_{lane.upper()}", 1)


def review_full(ctx: Context, forge: Forge) -> int | None:
	"""The open-PR count at `review` (all lanes) when it is at or above FACTORY_REVIEW_QUEUE_MAX, else None. Off at 0, the default."""
	limit = ctx.cfg.int("FACTORY_REVIEW_QUEUE_MAX", 0)
	if limit <= 0:
		return None
	waiting = len(forge.query("review"))
	return waiting if waiting >= limit else None


def rework(forge: Forge, lane: str) -> list[Change]:
	"""Changes sent back to this lane, oldest first."""
	return forge.query("rework", [f"builder:{lane}"])


def building(tracker: Tracker, lane: str) -> list[Item]:
	"""Issues the lane is building, whoever wrote them: they hold a WIP slot all the same."""
	return tracker.query("building", [f"builder:{lane}"], trusted_only=False)


def ready(tracker: Tracker, lane: str) -> list[Item]:
	"""The owner's issues ready for this lane in `queue_key` order. A stranger's issue never reaches a builder."""
	return tracker.query("ready", [f"builder:{lane}"], trusted_only=True)


def lane_of(flags: Iterable[str]) -> str:
	"""The builder lane a set of flags names (`builder:sonnet` -> sonnet); opus when none does."""
	lanes = sorted(f.removeprefix("builder:") for f in flags if f.startswith("builder:"))
	return lanes[0] if lanes else "opus"


def size_of(flags: Iterable[str]) -> str | None:
	"""The `size:S`-style flag in a set of flags, if any."""
	sizes = sorted(f for f in flags if f.startswith("size:"))
	return sizes[0] if sizes else None
