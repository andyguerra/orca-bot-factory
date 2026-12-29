"""propose <title> <body-file>: the one way the Improver, the codebase health check and the Medic file an issue (#51).

The issue is always created at `idea`, with no builder or size flag: a bot changing the factory's own rules waits for the
Navigator or the owner, who approves it by adding its size flag and then moving it to `ready`. The gate is this command, not a
sentence in a role file that an agent can forget. The Navigator's bot (FACTORY_NAVIGATOR_BOT) gets a planned item in Orca
and checks the proposal before the owner hears of it (#291); when Orca can't give it that item, the filing bot's own card
gets a Needs you item for the owner."""
from __future__ import annotations

from factory import runlog
from factory.context import Context
from factory.errors import Usage
from factory.orca import Orca, approve_description
from factory.ports import Forge, ItemId, Tracker, Unverified

from . import needs

IDEA = "factory:idea"  # the only label: never another stage, no builder or size flag
CHECK = "Check it, then approve it or ask the owner on this same item: factory/PLAYBOOK.md, Navigator, \"A bot's proposal\"."
ASK = "Approve it by adding its size label and then moving it to factory:ready, or close it."


def _hand_in(ctx: Context, orca: Orca, tracker: Tracker, item: ItemId, title: str) -> str:
	"""Put the proposal on the Navigator's card, else ask the owner on the filing bot's; "" or why the Navigator didn't get
	it, for the run log. Orca's calls never raise, so the filed issue stands without an item."""
	try:
		link = tracker.get(item).url
	except Unverified:
		link = tracker.url(item)
	bot = ctx.cfg.get("FACTORY_NAVIGATOR_BOT", "Monica")
	why = orca.add_item_for(bot, f"Proposal: {title}", approve_description(link, CHECK), link)
	if not why:
		return ""
	number = orca.add_item(f"Approve: {title}", approve_description(link, ASK), link)
	if number is None:
		return f"could not give it to {bot}: {why}; no item on the filing bot's card either"
	asked = orca.set_item(number, "needs-you", ASK)
	return f"could not give it to {bot}: {why}" + ("" if asked
		else f"; item {number} on the filing bot's card stays planned: Orca did not take its Needs you flag")


def run(ctx: Context, tracker: Tracker, forge: Forge, args: list[str], orca: Orca | None = None) -> int:
	if len(args) != 2 or not args[0].strip() or not args[1]:
		raise Usage("propose <title> <body-file>")
	title, body = args[0].strip(), needs.read(args[1])
	item = tracker.create(title, body, [IDEA])
	note = "propose stopped before the hand-in finished"
	try:
		print(f"ISSUE={item}")
		note = _hand_in(ctx, orca or Orca(), tracker, item, title)
	finally:
		runlog.append(ctx, "propose", f"issue#{item}", "proposed", note=note)
	return 0
