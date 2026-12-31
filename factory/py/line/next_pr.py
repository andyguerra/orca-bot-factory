"""next-pr <stage> [S|M]: prints the number of the next open PR at the stage in `in_queue_order`, filtered by size when
given (S: `size:S`, M: any other); exit 1 when there is none. The precheck of QA and the Shipper; the Reviewer's is `has-review`.

At `review` it passes over the PRs that `has-review` would send to be joined with the base (joins.py), and takes the first in
the queue when no other is left. It moves nothing. A review run notes in the run log which PR it picked, so that
`has-review` leaves that one alone."""
from __future__ import annotations

import sys

from factory import host, runlog, stations
from factory.context import Context
from factory.errors import Die, Usage
from factory.ports import Change, Forge, ItemId, Priority, Tracker, Unverified, branch_item, change_queue_key

from . import joins, mouse, ws

_STATION = {"review": "reviewer", "qa": "qa"}  # the station whose run picks its PR here, by stage
PICK_WAIT = 120  # seconds for the queue's lock: as long as Orca lets the scheduler's precheck live


def _sized(changes: list[Change], size: str) -> list[Change]:
	if size == "S":
		return [c for c in changes if "size:S" in c.flags]
	if size == "M":
		return [c for c in changes if "size:S" not in c.flags]
	return changes


def in_queue_order(ctx: Context, station: str, tracker: Tracker, changes: list[Change]) -> list[Change]:
	"""The changes in the order builders take items (`change_queue_key`), by the priority their item has now. All open items
	are read in one query. A change with no item, or whose item is not open, counts as normal. When the items cannot be read
	all do, and `station` logs why."""
	if len(changes) < 2:
		return changes
	priority: dict[ItemId | None, Priority]
	try:
		priority = {i.id: i.priority for i in tracker.query(trusted_only=False)}
	except Unverified as e:
		print(f"factory: {e}", file=sys.stderr)
		runlog.append(ctx, station, "-", "priority-error", "0", f"oldest first, priorities unknown: {e}")
		priority = {}
	return sorted(changes, key=lambda c: change_queue_key(c, priority.get(branch_item(c.branch) or c.item, Priority.NORMAL)))


def pick(ctx: Context, tracker: Tracker, forge: Forge, stage: str, size: str = "") -> Change | None:
	"""QA first takes a PR the owner just lent the mouse to, unless a run has the mouse now: that PR could only wait for it.
	Every station then takes the next at its own stage; at review, the next that is ready for it."""
	if stage == "qa" and mouse.holder(ctx) is None:
		lent = _sized([c for c in forge.query(None, ["qa:mouse-ok"]) if mouse.mouse_ready(c)], size)
		if lent:
			return lent[0]
	found = in_queue_order(ctx, _STATION.get(stage, "shipper"), tracker, _sized(forge.query(stage), size))
	if stage == "review" and len(found) > 1:
		return _ready(ctx, found)
	return found[0] if found else None


def _ready(ctx: Context, waiting: list[Change]) -> Change:
	try:
		queue = joins.Queue(ctx, waiting)
		return next((c for c in waiting if not _conflicts(queue, c)), waiting[0])
	except (host.GitError, OSError, ValueError):  # unknown: `has-review` logs why
		return waiting[0]


def _conflicts(queue: joins.Queue, change: Change) -> bool:
	try:
		return bool(queue.to_join(change))
	except host.GitError:
		return False


def _pick_in_run(ctx: Context, tracker: Tracker, forge: Forge, size: str) -> Change | None:
	"""A review run picks and notes its PR in one step for `has-review`, which could move the PR in between. Neither a lock that
	stays busy or cannot be opened nor a line that cannot be written stops the review."""
	found = None
	try:
		with host.lock(joins.queue_lock(ctx), PICK_WAIT):
			found = pick(ctx, tracker, forge, "review", size)
			if found:
				runlog.append(ctx, "review", f"pr#{found.id}", joins.PICKED)
	except OSError as e:
		print(f"factory: could not note the pick: {e}", file=sys.stderr)
		found = found or pick(ctx, tracker, forge, "review", size)
	return found


def run(ctx: Context, tracker: Tracker, forge: Forge, args: list[str]) -> int:
	if not 1 <= len(args) <= 2:
		raise Usage("next-pr <stage> [S|M]")
	size = args[1] if len(args) > 1 else ""
	if size not in ("", "S", "M"):
		raise Die("size must be S or M")
	in_run = stations.station_of(ctx.repo_root.name) == _STATION.get(args[0])  # any other run only looks at the queue
	found = _pick_in_run(ctx, tracker, forge, size) if in_run and args[0] == "review" else pick(ctx, tracker, forge, args[0], size)
	if found is None:
		return 1
	print(found.id, flush=True)
	if in_run:
		ws.show(ctx, tracker, forge, args[0], found.item or "", found.id)
	return 0
