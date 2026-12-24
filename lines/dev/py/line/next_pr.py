"""next-pr <stage> [S|M]: prints the number of the oldest open PR at the stage, filtered by size when given (S: `size:S`,
M: any other); exit 1 when there is none. The precheck of the Reviewer, QA and the Shipper."""
from __future__ import annotations

from factory import workspace
from factory.context import Context
from factory.errors import Die, Usage
from factory.ports import Change, Forge, Tracker

from . import mouse, ws

_STATION = {"review": "reviewer", "qa": "qa"}  # the station whose run picks its PR here, by stage


def _sized(changes: list[Change], size: str) -> list[Change]:
	if size == "S":
		return [c for c in changes if "size:S" in c.flags]
	if size == "M":
		return [c for c in changes if "size:S" not in c.flags]
	return changes


def pick(ctx: Context, forge: Forge, stage: str, size: str = "") -> Change | None:
	"""QA first takes a PR the owner just lent the mouse to, unless a run has the mouse now: that PR could only wait for it.
	Every station then takes the oldest at its own stage."""
	if stage == "qa" and mouse.holder(ctx) is None:
		lent = _sized([c for c in forge.query(None, ["qa:mouse-ok"]) if mouse.mouse_ready(c)], size)
		if lent:
			return lent[0]
	found = _sized(forge.query(stage), size)
	return found[0] if found else None


def run(ctx: Context, tracker: Tracker, forge: Forge, args: list[str]) -> int:
	if not 1 <= len(args) <= 2:
		raise Usage("next-pr <stage> [S|M]")
	size = args[1] if len(args) > 1 else ""
	if size not in ("", "S", "M"):
		raise Die("size must be S or M")
	found = pick(ctx, forge, args[0], size)
	if found is None:
		return 1
	print(found.id, flush=True)
	if workspace.station_of(ctx.repo_root.name) == _STATION.get(args[0]):  # any other run only looks at the queue
		ws.show(ctx, tracker, forge, args[0], found.item or "", found.id)
	return 0
