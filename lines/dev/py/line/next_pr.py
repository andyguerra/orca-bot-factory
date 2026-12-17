"""next-pr <stage> [S|M]: prints the number of the oldest open PR at the stage, filtered by size when given (S: `size:S`,
M: any other); exit 1 when there is none. The precheck of the Reviewer, QA and the Shipper."""
from __future__ import annotations

from factory.context import Context
from factory.errors import Die, Usage
from factory.ports import Change, Forge, Tracker

from . import ws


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


def pick(forge: Forge, stage: str, size: str = "") -> Change | None:
	"""QA first takes a PR the owner just lent the mouse to; every station then takes the oldest at its own stage."""
	if stage == "qa":
		lent = _sized([c for c in forge.query(None, ["qa:mouse-ok"]) if mouse_ready(c)], size)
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
	found = pick(forge, args[0], size)
	if found is None:
		return 1
	print(found.id)
	ws.show(ctx, args[0], found.item or "", found.title, found.id)  # a reviewer's or QA's run picks its PR here
	return 0
