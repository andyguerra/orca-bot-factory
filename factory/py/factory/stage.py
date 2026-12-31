"""stage issue|pr <id> <stage> [reason]: move an item or a change to a stage by hand or from an agent. The reason is
commented on it and goes in the run log; a move to needs-human also raises the owner's desktop alert with it and the
Needs you flag on the bot's card, which a move out of needs-human takes down; a move of an issue out of idea takes down
its Approve item (#125). An issue moves to ready only with exactly one `size:*` label."""
from __future__ import annotations

from . import notify, runlog
from .context import Context
from .errors import Die, Usage
from .ports import ChangeId, Forge, ItemId, Refused, Tracker, Unverified


def _work(tracker: Tracker, forge: Forge, kind: str, id: str) -> tuple[str, str, str, frozenset[str]] | None:
	"""The link and title of the work's flag, the work's own link, and its stages before the move; None when it cannot be
	read. The two links differ for a change that names an item."""
	try:
		if kind == "issue":
			item = tracker.get(ItemId(id))
			return item.url, f"#{item.id}: {item.title}", item.url, item.stages
		change = forge.get(ChangeId(id))
		return (*notify.work_of(tracker, change), change.url, change.stages)
	except Unverified:
		return None


def _check_size(tracker: Tracker, id: str) -> None:
	try:
		sizes = sorted(f for f in tracker.get(ItemId(id)).flags if f.startswith("size:"))
	except Unverified as e:
		raise Die(f"could not move issue {id} to ready: {e}") from e
	if len(sizes) != 1:
		raise Die(f"issue {id} needs exactly one size label to be ready, and it has {' and '.join(sizes) or 'none'}: "
			f"choose size:S (one place, clear) or size:M with `factory label {id} +<label>` (`-<label>` removes one), then move it again")


def run(ctx: Context, tracker: Tracker, forge: Forge, args: list[str]) -> int:
	if not 3 <= len(args) <= 4 or args[0] not in ("issue", "pr"):
		raise Usage("stage issue|pr <id> <stage> [reason]")
	kind, id, stage = args[:3]
	why = args[3] if len(args) > 3 else ""
	if kind == "issue" and stage == "ready":
		_check_size(tracker, id)
	work = _work(tracker, forge, kind, id)
	comment = f"→ **{stage}**: {why}"
	try:
		if kind == "issue":
			tracker.set_stage(ItemId(id), stage)
			if why:
				tracker.comment(ItemId(id), comment)
		else:
			forge.set_stage(ChangeId(id), stage)
			if why:
				forge.comment(ChangeId(id), comment)
	except (ValueError, Refused) as e:
		raise Die(f"could not move {kind} {id} to {stage}: {e}") from e
	runlog.append(ctx, "stage", f"{kind}#{id}", stage, "0", why)
	if stage == "needs-human":
		notify.needs_human(ctx, f"{kind}#{id}", id, why, **({"link": work[0], "title": work[1]} if work else {}))
	elif work and "needs-human" in work[3]:
		for link in dict.fromkeys((work[0], work[2])):  # ship flags a change on its own link when its item mark is wrong (#104)
			notify.left_needs_human(ctx, link, stage)
	if kind == "issue" and work and "idea" in work[3] and stage != "idea":
		notify.left_idea(work[0], stage)
	return 0
