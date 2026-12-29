"""cannot-join <pr> <report.md>: the builder's way out of a join (#366) when the PR and `main` contradict each other. The report
goes on the PR, the PR and its issue move to `needs-human`, and the Navigator's bot is told; the owner is alerted only when that
message cannot be sent. `factory stage` would alert the owner and move only one of the two: an issue left at `building` holds
its lane's place."""
from __future__ import annotations

from pathlib import Path

from factory import notify, runlog
from factory.context import Context
from factory.errors import Die, Usage
from factory.ports import Change, ChangeId, Forge, Refused, Tracker, branch_item

from . import lane as lanes
from .verdict import WITH_NAVIGATOR, stage_both


def _tell_navigator(ctx: Context, tracker: Tracker, change: Change, bot: str, unmoved: str) -> str:
	"""Returns "" when the message was sent, else why not."""
	return notify.hand_over(bot, f"PR {change.id} contradicts main",
		f"Project {ctx.cfg.get('FACTORY_REPO')}. The builder could not join this PR with main, because the two changes contradict "
		"each other. It changed nothing. The PR and its issue wait at needs-human for you, the Navigator.\n"
		+ (f"One of them did not get there, move it by hand: {unmoved}\n" if unmoved else "") +
		"\n"
		f"PR: {change.url} (the last comment says where they contradict)\nIssue: {notify.work_of(tracker, change)[0]}\n\n"
		"What to do: factory/PLAYBOOK.md, Navigator, \"A PR that could not be joined\". The owner was not alerted.\n")


def run(ctx: Context, tracker: Tracker, forge: Forge, args: list[str]) -> int:
	if len(args) != 2 or not all(args):
		raise Usage("cannot-join <pr> <report.md>")
	pr = ChangeId(args[0])
	try:
		report = Path(args[1]).read_text(encoding="utf-8", errors="replace").strip()
	except OSError as e:
		raise Die(f"could not read the report: {e}. Nothing written.") from e
	if not report:
		raise Die(f"the report {args[1]} is empty: say where the two changes contradict each other. Nothing written.")
	change = forge.get(pr)
	if not change.stages & {"building", "rework"}:  # a run that woke up late: the PR has moved on
		raise Die(f"PR #{pr} is at '{','.join(sorted(change.stages)) or 'no stage'}', not with a builder. Nothing written.")
	item = branch_item(change.branch)
	forge.comment(pr, f"### join · cannot be made\n\n{report}")
	unmoved = ""
	try:
		stage_both(tracker, forge, pr, item, "needs-human", "needs-human")
	except Refused as e:  # somebody must still hear of it: a second try is refused once the PR has moved
		unmoved = str(e)
	bot = ctx.cfg.get("FACTORY_NAVIGATOR_BOT")
	try:
		untold = _tell_navigator(ctx, tracker, change, bot, unmoved)
	except Exception as e:  # noqa: BLE001 the PR is already stopped: whatever failed, the owner hears of it instead
		untold = f"{type(e).__name__}: {e}"
	runlog.append(ctx, f"builder-{lanes.lane_of(change.flags)}", f"pr#{pr}", "stuck" if untold else WITH_NAVIGATOR, "0",
		"cannot be joined with main; " + (f"could not tell {bot}: {untold}" if untold else f"told {bot}") + (f"; not moved: {unmoved}" if unmoved else ""))
	if untold:
		link, title = notify.own_work(change)
		notify.needs_human(ctx, f"pr#{pr}", item or pr, f"PR #{pr} contradicts main and waits for a decision, and nobody could be told: "
			f"{untold}", link=link, title=title)
	print(f"PR={pr} " + (f"not moved: {unmoved}" if unmoved else "STAGE=needs-human"))
	return 0
