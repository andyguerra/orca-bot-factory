"""verdict <pr> <station> <verdict> [report.md]: a station's verdict on a PR.

station: review|qa|design. verdict: pass|changes|needs-human|noship, and needs-mouse (QA only): like needs-human, plus the
`qa:needs-mouse` mark so a later QA run picks the PR up when the owner adds `qa:mouse-ok`. The report body is read from a
(Markdown) file to keep its formatting.

The verdict is a comment that opens with `<!-- factory:<station>:<verdict> sha=<HEAD> -->`. The mark records the PR's HEAD at
verdict time, so the Shipper merges only the approved commit. Everything that can fail is read before the first write: a
verdict is never written without its SHA, for a PR that left the station's stage (a PR that waits at `needs-human` for the
mouse counts as at `qa` for the run holding the mouse for it), or for a verdict that does not exist. A QA verdict, or its
refusal as stale, ends that run's hold on the mouse; another run's lock stays.
"""
from __future__ import annotations

import re
from pathlib import Path

from factory import notify, runlog
from factory.context import Context
from factory.errors import Die, Usage
from factory.ports import ChangeId, Forge, ItemId, Refused, Tracker, Unverified, branch_item, verdicts_in

from . import escalate, mouse, needs
from .mouse import waits_for_mouse
from . import lane as lanes

RESULTS = ("pass", "changes", "needs-human", "noship", "needs-mouse")
STAGED = ("review", "qa", "design")  # the stations whose verdict is valid only while the PR is at their stage
FULL_SHA = re.compile(r"[0-9a-f]{40}")
NEXT_STAGE = {"review": "qa"}  # after a pass; any other station goes to approved
NEEDS_LINE = ("review", "qa")  # the stations whose report must say what each need of their steps was done with (#26)


def _report(path: str) -> str:
	"""The report file's text without its trailing newlines; a stand-in when no file is given or it cannot be read."""
	try:
		return Path(path).read_text(encoding="utf-8", errors="replace").rstrip("\n") if path else "(no report)"
	except OSError:
		return "(no report)"


def _stage(tracker: Tracker, forge: Forge, pr: str, item: str | None, pr_stage: str, item_stage: str) -> None:
	forge.set_stage(ChangeId(pr), pr_stage)
	if item:
		tracker.set_stage(ItemId(item), item_stage)


def verdict(ctx: Context, tracker: Tracker, forge: Forge, pr: str, station: str, result: str, report: str = "") -> tuple[str, int]:
	"""Give the verdict. Returns the verdict as logged (`stuck` when a send-back passed the round limit) and the rounds so far."""
	if not re.fullmatch(r"[a-z]+", station):
		raise Die(f"invalid station: {station}")
	if result not in RESULTS:
		raise Die(f"invalid verdict: {result}")
	if result == "needs-mouse" and station != "qa":
		raise Die("only QA may give needs-mouse")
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
	if not FULL_SHA.fullmatch(change.head_sha):
		raise Die(f"could not read the HEAD of PR #{pr} ('{change.head_sha}'): no verdict written, run again later.")
	before = sum(v.result == "changes" for v in earlier)  # the run log's `rounds`: send-backs before this verdict
	rounds = before + (result == "changes")
	item = branch_item(change.branch)

	forge.comment(ChangeId(pr), f"<!-- factory:{station}:{result} sha={change.head_sha} -->\n### {station} · {result}\n\n{text}")
	if station == "qa":  # the verdict is recorded, so this run is done with the mouse, whatever fails below
		mouse.give_back(ctx, pr)
	logged = result
	alert = ""  # the reason for the owner's alert when the PR moves to needs-human
	if result == "pass":
		nxt = NEXT_STAGE.get(station, "approved")
		_stage(tracker, forge, pr, item, nxt, nxt)
	elif result == "changes":
		if rounds > ctx.cfg.int("FACTORY_MAX_ROUNDS", 2):
			_stage(tracker, forge, pr, item, "needs-human", "needs-human")
			logged = "stuck"
			alert = f"{station} sent PR #{pr} back {rounds} times, past the round limit"
		else:
			_stage(tracker, forge, pr, item, "rework", "building")
			# Sonnet gets one round to fix its own work; a second send-back moves it to Opus. (Before 30/11 it moved on the first:
			# 16/28 Sonnet PRs escalated, and Opus re-read from scratch for mistakes Sonnet could fix itself.)
			if item and rounds >= 2 and lanes.lane_of(change.flags) == "sonnet":
				try:
					escalate.escalate(ctx, tracker, forge, item, f"sent back by {station}, round {rounds}", pr)
				except (Die, Unverified, Refused):
					pass
	else:  # needs-human, noship, needs-mouse
		_stage(tracker, forge, pr, item, "needs-human", "needs-human")
		alert = f"{station} gave {result} on PR #{pr}"
		if result == "needs-mouse":
			forge.set_flags(ChangeId(pr), add=["qa:needs-mouse"])
	if lent and result != "needs-mouse":
		forge.set_flags(ChangeId(pr), remove=["qa:needs-mouse"])
		if not alert:  # the PR left needs-human: take its Needs you flag down (#41)
			notify.left_needs_human(ctx, notify.work_of(tracker, change)[0], "rework" if result == "changes" else "approved")
	runlog.append(ctx, station, f"pr#{pr}", logged, str(before))
	if alert:
		link, title = notify.work_of(tracker, change)
		notify.needs_human(ctx, f"pr#{pr}", item or pr, alert, link=link, title=title)
	return logged, rounds


def run(ctx: Context, tracker: Tracker, forge: Forge, args: list[str]) -> int:
	if not 3 <= len(args) <= 4 or not all(args[:3]):
		raise Usage("verdict <pr> <station> <verdict> [report.md]")
	pr, station, result = args[:3]
	logged, rounds = verdict(ctx, tracker, forge, pr, station, result, args[3] if len(args) > 3 else "")
	print(f"PR={pr} STATION={station} VERDICT={logged} ROUNDS={rounds}")
	return 0
