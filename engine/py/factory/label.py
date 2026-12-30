"""label [pr] <id> +label -label ...: add and remove labels on an item, or on a change with `pr`. Stage changes (factory:*
labels) go through `stage`. `+qa:batch` is refused where no QA batch run can happen (#376)."""
from __future__ import annotations

from .context import Context
from .errors import Die, Usage
from .ports import ChangeId, Forge, ItemId, Refused, Tracker

CHECK_NOW = 'So check the change now, in this run (PLAYBOOK, "When real use is required", "Not possible here")'
QA_BATCH = "qa:batch"


def _check_qa_batch(ctx: Context) -> None:
	"""The label promises that a later run uses the change for real: that takes a station for it and a way to start the app."""
	try:
		stations = ctx.stations().stations
	except (OSError, ValueError) as e:
		raise Die(f"{QA_BATCH} refused, no label changed: the station table cannot be read ({e}). {CHECK_NOW}") from e
	missing = []
	if not any(st.precheck == ("factory", "has-qa-batch") for st in stations):
		missing.append(f"no station in {ctx.table_file.as_posix()} has the precheck `factory has-qa-batch`")
	if not ctx.cfg.get("FACTORY_RUN_APP"):
		missing.append("the setting FACTORY_RUN_APP is empty, so nothing starts the app")
	if missing:
		raise Die(f"{QA_BATCH} refused, no label changed: no QA batch run can happen here: {'; '.join(missing)}. {CHECK_NOW}")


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
	if QA_BATCH in add:
		_check_qa_batch(ctx)
	try:
		if on_change:
			forge.set_flags(ChangeId(id), add, remove)
		else:
			tracker.set_flags(ItemId(id), add, remove)
	except Refused as e:
		raise Die(f"could not change the labels on #{id}: {e}") from e
	return 0
