"""verdict <pr> <station> <verdict> [report.md] [reviewed-sha]: a station's verdict on a PR.

station: review|qa|design. verdict: pass|changes|needs-human|noship, and needs-mouse (QA only): like needs-human, plus the
`qa:needs-mouse` mark so a later QA run picks the PR up when the owner adds `qa:mouse-ok`. The report body is read from a
(Markdown) file to keep its formatting.

Review and QA also pass `reviewed-sha`, the PR's HEAD their run read when it started, before the work (#158). When HEAD has
moved since, nobody checked the new commit: nothing is written, the PR keeps its stage and is checked again on the new HEAD.

The verdict is a comment that opens with `<!-- factory:<station>:<verdict> sha=<HEAD> -->`. The mark records the commit the
verdict covers, so the Shipper merges only the approved commit. Everything that can fail is read before the first write: a
verdict is never written without its SHA, for a PR that left the station's stage (a PR that waits at `needs-human` for the
mouse counts as at `qa` for the run holding the mouse for it), for a commit the station did not check, or for a verdict that
does not exist. One for a PR that does not go into the base branch is refused in the same way (#387).
A run whose station's lease another run holds now is refused too (still_mine.require_lease, #229). A QA
verdict, or its refusal as stale or for its lease, ends that run's hold on the mouse; another run's lock stays.

The item is the one the PR's branch names (#193). When it cannot be read, no verdict is written; a number that is a closed
issue or a pull request is no item, so the PR moves alone.

A `changes` past FACTORY_MAX_ROUNDS stops the PR at `needs-human` and hands it to the Navigator's bot, not to the owner
(#236): a PR that keeps coming back often has an unclear issue. The owner is alerted only when that message cannot be sent.

A `pass` that would move the PR to `approved` moves it to `needs-human` when only the owner can approve it (protected.py).
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import NoReturn

from factory import notify, runlog
from factory.context import Context
from factory.errors import Die, Usage
from factory.ports import Change, ChangeId, Forge, ItemId, Refused, Tracker, Unverified, branch_item, verdicts_in

from . import mouse, needs, protected, still_mine
from .mouse import waits_for_mouse

RESULTS = ("pass", "changes", "needs-human", "noship", "needs-mouse")
STAGED = ("review", "qa", "design")  # the stations whose verdict is valid only while the PR is at their stage
FULL_SHA = re.compile(r"[0-9a-f]{40}")
NEXT_STAGE = {"review": "qa"}  # after a pass; any other station goes to approved
NEEDS_LINE = ("review", "qa")  # the stations whose report must say what each need of their steps was done with (#26)
CHECKED = ("review", "qa")  # the stations that name the commit they checked
WITH_NAVIGATOR = "stuck:navigator"  # the run log's result for a stopped PR the Navigator was told about; the digest reads it


def _report(path: str) -> str:
	"""The report file's text without its trailing newlines; a stand-in when no file is given or it cannot be read."""
	try:
		return Path(path).read_text(encoding="utf-8", errors="replace").rstrip("\n") if path else "(no report)"
	except OSError:
		return "(no report)"


def stage_both(tracker: Tracker, forge: Forge, pr: str, item: str | None, pr_stage: str, item_stage: str) -> None:
	forge.set_stage(ChangeId(pr), pr_stage)
	if item:
		tracker.set_stage(ItemId(item), item_stage)


def _require_base(ctx: Context, change: Change) -> None:
	"""A verdict is on what the change brings to the base branch; refuse one for a change that goes into another branch."""
	base = ctx.cfg.get("FACTORY_BASE")
	if change.base != base:
		raise Die(f"PR #{change.id} goes into '{change.base}', not '{base}'. No verdict written. Put it right with "
			f"`gh pr edit {change.id} -R {ctx.cfg.get('FACTORY_REPO')} --base {base}`, check what the PR changes in '{base}', then give the verdict again.")


def _refuse_stale_sha(ctx: Context, forge: Forge, pr: str, station: str, checked: str, head: str) -> NoReturn:
	"""HEAD moved after the run started: log it, end a QA run's mouse loan, and refuse the verdict."""
	runlog.append(ctx, station, f"pr#{pr}", "stale-sha", "", f"checked {checked[:12]}, HEAD is now {head[:12]}")
	untold = ""
	if station == "qa":
		loaned = mouse.holds(ctx, pr)  # only a `mouse claim` that took the owner's `qa:mouse-ok` leaves the lock
		mouse.give_back(ctx, pr)
		if loaned:
			try:
				forge.comment(ChangeId(pr), f"QA used the owner's mouse loan (`{mouse.FLAG}`) on {checked[:12]}, but the PR's HEAD "
					f"moved to {head[:12]} before the verdict, so **no verdict was written and the loan is used up**. The mouse is "
					f"free again. For QA to use the mouse on the new HEAD, add `{mouse.FLAG}` again.")
			except (Unverified, Refused) as e:
				untold = f" Could not tell the owner on the PR that the mouse loan is used up ({e}): tell them."
	raise Die(f"PR #{pr}: this run checked {checked[:12]} but HEAD is now {head[:12]}. No verdict written; the PR keeps its "
		f"stage and is checked again on the new HEAD. Stopping this run.{untold}")


def _item(ctx: Context, tracker: Tracker, change: Change, station: str, result: str) -> ItemId | None:
	"""The open issue the PR's branch names, or None. One that cannot be read refuses the verdict: log it, and alert the
	owner when the verdict was for them."""
	named = branch_item(change.branch)
	if not named:
		return None
	try:
		item = tracker.get(named)
	except Unverified as e:
		why = f"could not read item {named}, which the branch {change.branch} names: {e}"
		runlog.append(ctx, station, f"pr#{change.id}", "item-unread", "", why)
		if result not in ("pass", "changes"):  # no link: the PR did not move, so there is no Needs you flag to take down later
			notify.needs_human(ctx, f"pr#{change.id}", change.id, f"{station} gave {result} on PR #{change.id}, not written: {why}")
		raise Die(f"PR #{change.id}: {why}. No verdict written; the PR keeps its stage.") from e
	return named if item.open and not item.is_change else None


def _tell_navigator(ctx: Context, tracker: Tracker, forge: Forge, change: Change, item: ItemId | None, bot: str, rounds: int) -> str:
	"""Hand the stopped PR to the Navigator's bot. Returns "" when the message was sent, else why not."""
	try:
		report = [c.url for c in forge.comments(change.id) if verdicts_in([c])][-1]
	except (Unverified, IndexError):
		report = change.url
	issue = f"Issue: {notify.work_of(tracker, change)[0]}\n" if item else ""
	return notify.hand_over(bot, f"PR {change.id} came back {rounds} times",
		f"Project {ctx.cfg.get('FACTORY_REPO')}. This PR came back {rounds} times and waits at needs-human for you, the Navigator.\n\n"
		f"PR: {change.url}\n{issue}Last report: {report}\n\n"
		"What to do: factory/PLAYBOOK.md, Navigator, \"A PR sent back past the round limit\". The owner was not alerted.\n")


def _held(ctx: Context, forge: Forge, change: Change) -> str:
	"""Why this passed change waits for the owner; "" when it does not, or the owner has approved this commit already."""
	why = protected.why_held(ctx, forge, change)
	try:
		return "" if why and protected.owner_approved(change, change.head_sha) else why
	except Unverified:
		return why


def verdict(ctx: Context, tracker: Tracker, forge: Forge, pr: str, station: str, result: str, report: str = "",  # noqa: C901 older than the limit (#177)
		reviewed: str = "") -> tuple[str, int]:
	"""Give the verdict. Returns the verdict (`stuck` when a send-back passed the round limit) and the rounds so far."""
	if not re.fullmatch(r"[a-z]+", station):
		raise Die(f"invalid station: {station}")
	if result not in RESULTS:
		raise Die(f"invalid verdict: {result}")
	if result == "needs-mouse" and station != "qa":
		raise Die("only QA may give needs-mouse")
	still_mine.require_lease(ctx, station, pr)
	if station in CHECKED and not FULL_SHA.fullmatch(reviewed):
		raise Die(f"a {station} verdict needs the commit the run checked (the PR's HEAD read when the run started) as its "
			f"5th argument, a full SHA; got '{reviewed}'. No verdict written. Do not read HEAD again now: "
			"without the value read at the start, end the run without a verdict.")
	text = _report(report)
	if station in NEEDS_LINE:
		needs.require(text, "the report")
	try:
		change = forge.get(ChangeId(pr))
		earlier = verdicts_in(forge.comments(ChangeId(pr)))
	except Unverified as e:
		raise Die(f"could not read PR #{pr}: {e}. No verdict written, run again later.") from e
	# A run that hung (Codex out of limit, resumed by Orca later) may wake up after the other lane finished the PR;
	# then it must not change the stage.
	# The run holding the mouse for a PR that waits at needs-human (`qa:needs-mouse`) gives that PR its verdict as if it were at qa.
	lent = station == "qa" and waits_for_mouse(change) and mouse.holds(ctx, pr)
	if station in STAGED and station not in change.stages and not lent:
		if station == "qa":
			mouse.give_back(ctx, pr)
		have = ",".join(sorted(change.stages))
		runlog.append(ctx, station, f"pr#{pr}", "stale", "", f"PR is at '{have}', no longer {station}")
		raise Die(f"PR #{pr} is at '{have or 'no stage'}', no longer {station}: another run already finished it. "
			"No verdict written; stopping this run.")
	_require_base(ctx, change)
	if not FULL_SHA.fullmatch(change.head_sha):
		raise Die(f"could not read the HEAD of PR #{pr} ('{change.head_sha}'): no verdict written, run again later.")
	if station in CHECKED and reviewed != change.head_sha:
		_refuse_stale_sha(ctx, forge, pr, station, reviewed, change.head_sha)
	before = sum(v.result == "changes" for v in earlier)  # the run log's `rounds`: send-backs before this verdict
	rounds = before + (result == "changes")
	item = _item(ctx, tracker, change, station, result)

	forge.comment(ChangeId(pr), f"<!-- factory:{station}:{result} sha={change.head_sha} -->\n### {station} · {result}\n\n{text}")
	if station == "qa":  # the verdict is recorded, so this run is done with the mouse, whatever fails below
		mouse.give_back(ctx, pr)
	given = entry = result  # what the caller is told, and the run log's result
	note = ""  # the run log's note
	held = ""  # why a passed PR waits for the owner instead of going to approved
	alert = ""  # the reason for the owner's alert when the PR moves to needs-human
	if result == "pass":
		nxt = NEXT_STAGE.get(station, "approved")
		qa = [(v.result, v.sha) for v in earlier if v.station == "qa"]
		if station == "review" and qa[-1:] == [("pass", change.head_sha)]:
			nxt = "approved"  # QA already passed this commit (ship sent it back for review's): no second QA run
		if nxt == "approved":
			held = _held(ctx, forge, change)
		stage_both(tracker, forge, pr, item, "needs-human" if held else nxt, nxt)
	elif result == "changes":
		if rounds > ctx.cfg.int("FACTORY_MAX_ROUNDS"):
			stage_both(tracker, forge, pr, item, "needs-human", "needs-human")
			given = "stuck"
			bot = ctx.cfg.get("FACTORY_NAVIGATOR_BOT")
			try:
				untold = _tell_navigator(ctx, tracker, forge, change, item, bot, rounds)
			except Exception as e:  # noqa: BLE001 the PR is already stopped: whatever failed, the owner hears of it instead
				untold = f"{type(e).__name__}: {e}"
			if untold:
				entry, note = given, f"could not tell {bot}: {untold}"
				alert = f"{station} sent PR #{pr} back {rounds} times, past the round limit; {note}"
			else:
				entry, note = WITH_NAVIGATOR, f"told {bot}"
		else:
			stage_both(tracker, forge, pr, item, "rework", "building")
	else:  # needs-human, noship, needs-mouse
		stage_both(tracker, forge, pr, item, "needs-human", "needs-human")
		alert = f"{station} gave {result} on PR #{pr}"
		if result == "needs-mouse":
			forge.set_flags(ChangeId(pr), add=["qa:needs-mouse"])
	if lent and result != "needs-mouse":
		forge.set_flags(ChangeId(pr), remove=["qa:needs-mouse"])
		if not alert:  # the PR no longer waits on the owner: take its Needs you flag down (#41)
			where = "the Navigator" if entry == WITH_NAVIGATOR else "rework" if result == "changes" else "the owner's approval" if held else "approved"
			links = [notify.work_of(tracker, change)[0], *([] if item else [change.url])]  # raised before its issue closed, or after
			for link in dict.fromkeys(links):
				notify.left_needs_human(ctx, link, where)
	runlog.append(ctx, station, f"pr#{pr}", entry, str(before), note)
	if held:
		runlog.append(ctx, "stage", f"pr#{pr}", "needs-human", "0", held)
		protected.ask_owner(ctx, forge, change, change.head_sha, held)
	if alert:
		try:
			link, title = notify.work_of(tracker, change) if item else notify.own_work(change)
		except Exception as e:  # noqa: BLE001 the read that kept the message from going out can fail here again
			ctx.log_error(f"factory verdict: the alert for PR #{pr} links the PR, its issue could not be read: {type(e).__name__}: {e}")
			link, title = notify.own_work(change)
		notify.needs_human(ctx, f"pr#{pr}", item or pr, alert, link=link, title=title)
	return given, rounds


def run(ctx: Context, tracker: Tracker, forge: Forge, args: list[str]) -> int:
	if not 3 <= len(args) <= 5 or not all(args[:3]):
		raise Usage("verdict <pr> <station> <verdict> [report.md] [reviewed-sha]")
	pr, station, result = args[:3]
	report, reviewed = (args[3:] + ["", ""])[:2]
	given, rounds = verdict(ctx, tracker, forge, pr, station, result, report, reviewed)
	print(f"PR={pr} STATION={station} VERDICT={given} ROUNDS={rounds}")
	return 0
