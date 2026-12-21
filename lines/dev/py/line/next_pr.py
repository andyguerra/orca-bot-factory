"""next-pr <stage> [S|M]: prints the number of the oldest open PR at the stage, filtered by size when given (S: `size:S`,
M: any other); exit 1 when there is none. The precheck of the Reviewer, QA and the Shipper. At review and qa it first hands
every PR there that conflicts with the base to the Medic (`verdict.conflict_check`, #169) and takes the oldest of the rest.

Only one caller moves the PRs at a stage at a time: `factory tick` runs a station's precheck only while that station holds no
lease, and the station's own run calls this under its lease; review and qa are different PRs, and the Medic reads only
needs-human ones."""
from __future__ import annotations

from factory import workspace
from factory.context import Context
from factory.errors import Die, Usage
from factory.ports import Change, Forge, Tracker

from . import ws

_STATION = {"review": "reviewer", "qa": "qa"}  # the station whose run picks its PR here, by stage
_CHECKED = ("review", "qa")  # the stages whose PRs are checked for a conflict with the base before they are taken


def waits_for_mouse(c: Change) -> bool:
	"""At `needs-human` with the `qa:needs-mouse` mark QA itself wrote: the PR waits for a mouse loan. The one definition of that state."""
	return "needs-human" in c.stages and "qa:needs-mouse" in c.flags


def mouse_ready(c: Change) -> bool:
	"""The owner lent QA the real mouse (`qa:mouse-ok`) and the PR is at `qa`, or waits for the mouse (`waits_for_mouse`).
	Anywhere else the label has no effect. `mouse claim` applies the same rule."""
	return "qa:mouse-ok" in c.flags and ("qa" in c.stages or waits_for_mouse(c))


def _sized(changes: list[Change], size: str) -> list[Change]:
	if size == "S":
		return [c for c in changes if "size:S" in c.flags]
	if size == "M":
		return [c for c in changes if "size:S" not in c.flags]
	return changes


def pick(ctx: Context, tracker: Tracker, forge: Forge, stage: str, size: str = "") -> Change | None:
	"""QA first takes a PR the owner just lent the mouse to; every station then takes the oldest at its own stage that does
	not conflict with the base."""
	from . import verdict  # here, not at the top: verdict imports this module
	if stage == "qa":
		lent = _sized([c for c in forge.query(None, ["qa:mouse-ok"]) if mouse_ready(c)], size)
		if lent:
			return lent[0]
	queue = _sized(forge.query(stage), size)
	if stage in _CHECKED:  # every conflicting PR at the stage, not only those ahead of the one taken
		queue = [c for c in queue if not verdict.conflict_check(ctx, tracker, forge, c, stage)]
	return queue[0] if queue else None


def run(ctx: Context, tracker: Tracker, forge: Forge, args: list[str]) -> int:
	if not 1 <= len(args) <= 2:
		raise Usage("next-pr <stage> [S|M]")
	size = args[1] if len(args) > 1 else ""
	if size not in ("", "S", "M"):
		raise Die("size must be S or M")
	found = pick(ctx, tracker, forge, args[0], size)
	if found is None:
		return 1
	print(found.id, flush=True)
	if workspace.station_of(ctx.repo_root.name) == _STATION.get(args[0]):  # any other run only looks at the queue
		ws.show(ctx, tracker, forge, args[0], found.item or "", found.id)
	return 0
