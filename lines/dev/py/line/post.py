"""post new <file> "<title>" [label ...] | post <item> <file>: what the navigator, architect and medic write to the
tracker. `new` files the file as an issue with those labels (bot proposals go through propose.py instead, #51); `<item>`
comments it on that item (an architecture note, a report). Like `open-pr` and `verdict`, it refuses a file without its
`Needs:` line (needs.py, #47). Prints ISSUE=<id>."""
from __future__ import annotations

from pathlib import Path

from factory.context import Context
from factory.errors import Die, Usage
from factory.ports import Forge, ItemId, Tracker

from . import needs

USAGE = 'post new <file> "<title>" [label ...] | post <item> <file>'


def _read(path: str) -> str:
	try:
		text = Path(path).read_text(encoding="utf-8", errors="replace").rstrip("\n")
	except OSError as e:
		raise Die(f"cannot read {path}: {e.strerror}") from e
	needs.require(text, path)
	return text


def run(ctx: Context, tracker: Tracker, forge: Forge, args: list[str]) -> int:
	if len(args) >= 3 and args[0] == "new" and args[1] and args[2]:
		text = _read(args[1])
		item = tracker.create(args[2], text, args[3:])
	elif len(args) == 2 and args[0] and args[0] != "new" and args[1]:
		text = _read(args[1])
		item = ItemId(args[0])
		tracker.comment(item, text)
	else:
		raise Usage(USAGE)
	print(f"ISSUE={item}")
	return 0
