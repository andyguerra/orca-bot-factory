"""label [pr] <id> +label -label ...: add and remove labels on an item, or on a change with `pr`. Stage changes (factory:*
labels) go through `stage`."""
from __future__ import annotations

from .context import Context
from .errors import Die, Usage
from .ports import ChangeId, Forge, ItemId, Refused, Tracker


def run(ctx: Context, tracker: Tracker, forge: Forge, args: list[str]) -> int:
	on_change = args[:1] == ["pr"]
	if on_change:
		args = args[1:]
	if len(args) < 2:
		raise Usage("label [pr] <id> +label -label ...")
	id, edits = args[0], args[1:]
	add, remove = [], []
	for a in edits:
		if a.startswith("+") and len(a) > 1:
			add.append(a[1:])
		elif a.startswith("-") and len(a) > 1:
			remove.append(a[1:])
		else:
			raise Die(f"argument '{a}' must start with + or -")
	try:
		if on_change:
			forge.set_flags(ChangeId(id), add, remove)
		else:
			tracker.set_flags(ItemId(id), add, remove)
	except Refused as e:
		raise Die(f"could not change the labels on #{id}: {e}") from e
	return 0
