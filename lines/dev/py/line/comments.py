"""comments [pr] <id>: the comments a run acts on, of an item, or of a change with `pr`: a station's report, the architecture
note, the owner's word. It prints the trusted ones (`Comment.trusted`), oldest first, and says how many others there are."""
from __future__ import annotations

from factory.context import Context
from factory.errors import Usage
from factory.ports import ChangeId, Forge, ItemId, Tracker


def run(ctx: Context, tracker: Tracker, forge: Forge, args: list[str]) -> int:
	on_change = args[:1] == ["pr"]
	ids = args[1:] if on_change else args
	if len(ids) != 1 or not ids[0]:
		raise Usage("comments [pr] <id>")
	found = forge.comments(ChangeId(ids[0])) if on_change else tracker.comments(ItemId(ids[0]))
	shown = [c for c in found if c.trusted]
	for c in shown:
		print(f"===== {c.author} · {c.created_at} · {c.url}\n{c.body}\n")
	print(f"===== {len(shown)} shown; {len(found) - len(shown)} by other accounts not shown" + ("; pull request reviews are not read" if on_change else ""))
	return 0
