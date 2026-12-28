"""post new <file> "<title>" [label ...] | post <item> <file>: what the navigator, architect, medic and improver write
to the tracker. `new` files the file as an issue with those labels, work always at `factory:idea` and a report (REPORTS)
at no stage (#121; bot proposals go through propose.py, #51); `<item>` comments it on that item (an architecture note, a
report). Like `open-pr` and `verdict`, it refuses a file without its `Needs:` line (needs.py, #47). Prints ISSUE=<id>."""
from __future__ import annotations

from factory.context import Context
from factory.errors import Die, Usage
from factory.github import DEFAULT_STAGES, STAGE_PREFIX
from factory.ports import Forge, ItemId, Tracker

from . import needs

IDEA = STAGE_PREFIX + "idea"
REPORTS = {"factory:compass", "factory:polish", "factory:report"}  # not work: at idea the digest lists them as ideas to approve
USAGE = 'post new <file> "<title>" [label ...] | post <item> <file>'


def run(ctx: Context, tracker: Tracker, forge: Forge, args: list[str]) -> int:
	if len(args) >= 3 and args[0] == "new" and args[1] and args[2]:
		text = needs.read(args[1])
		# GitHub finds a label in any letter case, so `Factory:Ready` is `factory:ready`.
		labels = [x.casefold() if x.casefold().startswith(STAGE_PREFIX) else x for x in map(str.strip, args[3:])]
		stages = {(STAGE_PREFIX + s).casefold() for s in (ctx.cfg.get("FACTORY_STAGES") or DEFAULT_STAGES).split()}
		other = [x for x in dict.fromkeys(labels) if x in stages and x != IDEA]
		if other:
			raise Die(f"post new files at {IDEA} only, not {', '.join(other)}: file it, then move it with "
				f"`factory stage issue <n> <stage>` (only the owner or the Navigator moves work to ready)")
		item = tracker.create(args[2], text, labels if IDEA in labels or REPORTS & set(labels) else [IDEA, *labels])
	elif len(args) == 2 and args[0] and args[0] != "new" and args[1]:
		text = needs.read(args[1])
		item = ItemId(args[0])
		tracker.comment(item, text)
	else:
		raise Usage(USAGE)
	print(f"ISSUE={item}")
	return 0
