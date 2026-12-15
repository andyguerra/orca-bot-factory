"""propose <title> <body-file>: the one way the Improver, the codebase health check and the Medic file an issue (#51).

The issue is always created at `idea`, with no builder or size flag: a bot changing the factory's own rules waits for a
person, who approves it by moving it to `ready` and adding those flags. The gate is this command, not a sentence in a
role file that an agent can forget. The filing bot's card in Orca gets a Needs you item, so the owner hears about it."""
from __future__ import annotations

from factory import runlog
from factory.context import Context
from factory.errors import Usage
from factory.orca import APPROVE_MARK, Orca
from factory.ports import Forge, ItemId, Tracker, Unverified

from . import needs

IDEA = "factory:idea"  # the only label: never another stage, no builder or size flag
ASK = "Approve it by moving it to factory:ready and adding its builder and size labels, or close it."


def _ask_owner(orca: Orca, tracker: Tracker, item: ItemId, title: str) -> None:
	"""The Needs you item. Orca's calls log why they fail and never raise, so the filed issue stands without it."""
	try:
		link = tracker.get(item).url
	except Unverified:
		return
	number = orca.add_item(f"Approve: {title}", f"A bot proposes {link}. {ASK}\n\n{APPROVE_MARK}", link)
	if number is not None:
		orca.set_item(number, "needs-you", ASK)


def run(ctx: Context, tracker: Tracker, forge: Forge, args: list[str], orca: Orca | None = None) -> int:
	if len(args) != 2 or not args[0].strip() or not args[1]:
		raise Usage("propose <title> <body-file>")
	title, body = args[0].strip(), needs.read(args[1])
	item = tracker.create(title, body, [IDEA])
	runlog.append(ctx, "propose", f"issue#{item}", "proposed")
	print(f"ISSUE={item}")
	_ask_owner(orca or Orca(), tracker, item, title)
	return 0
