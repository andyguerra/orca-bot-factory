"""digest: the daily digest, posted as a comment on the digest thread (the tracker's notifications reach the owner's phone)
and printed. It says what shipped in the last 24 hours, what waits on the owner and, when there is any, on the Navigator,
how many items sit at each stage, and what the stations did. A section that cannot be read stops the digest: a digest with
an empty "Waiting on the owner" that was only unreadable would mislead."""
from __future__ import annotations

import sys
from collections import Counter
from datetime import datetime, timedelta

from factory import clock, notify, runlog
from factory.context import Context
from factory.errors import Die, Usage
from factory.ports import Change, Forge, ItemId, Tracker, Unverified, branch_item

from . import mouse
from .verdict import WITH_NAVIGATOR

PIPELINE = ("ready", "building", "review", "qa", "approved")
BUILDERS = {"builder:opus", "builder:sonnet"}


def _with_navigator(runs: list[dict], stopped: list[Change]) -> tuple[set[str], set[str]]:
	"""The PRs among `stopped` that wait on the Navigator, and their items: those whose last move in the run log, the PR's or
	its item's, is the stop the Navigator was told about. Anything later (a question to the owner), or a log that does not say,
	leaves them with the owner."""
	last = {r.get("ref"): (n, r.get("result")) for n, r in enumerate(runs) if "place" in r and r.get("outcome") != "stale"}
	prs, items = set(), set()
	for c in stopped:
		item = branch_item(c.branch)
		moves = [last[ref] for ref in (f"pr#{c.id}", f"issue#{item}") if ref in last]
		if moves and max(moves)[1] == WITH_NAVIGATOR:
			prs.add(c.id)
			items.add(item)
	return prs, items


def build(ctx: Context, tracker: Tracker, forge: Forge, since: str, today: str) -> str:
	def waiting(stage: str):
		return tracker.query(stage, trusted_only=False)

	log = list(runlog.read(ctx))
	issues, prs = waiting("needs-human"), forge.query("needs-human")
	nav_prs, nav_items = _with_navigator(log, prs)
	out = [f"## 📋 Digest {today}", "", "**Shipped**"]
	out += [f"- #{c.id} {c.title}" for c in forge.merged_since(since) if BUILDERS & c.flags]
	out += ["", "**Waiting on the owner**"]
	out += [f"- #{i.id} {i.title}" for i in issues if i.id not in nav_items]
	out += [f"- PR #{c.id} {c.title}" for c in prs if c.id not in nav_prs]
	out += [f"- 🎨 #{i.id} {i.title} (design to be chosen)" for i in waiting("design")]
	out += [f"- 🏛 #{i.id} {i.title} (architecture to be closed)" for i in waiting("arch")]
	if held := mouse.holder(ctx):
		out.append(f"- 🖱 PR #{held.pr}: {held.run or 'an unnamed run'} has held the real mouse since {held.since}. If that "
			f"run has stopped, free the mouse from the main checkout: `factory/bin/factory mouse release pr#{held.pr}`")
	ideas = [i for i in waiting("idea") if "parked" not in i.flags]  # a parked one waits for a moment, not for a person
	if nav_prs or ideas:
		out += ["", "**Waiting on the Navigator**"]
		out += [f"- #{i.id} {i.title}" for i in issues if i.id in nav_items]
		out += [f"- PR #{c.id} {c.title}" for c in prs if c.id in nav_prs]
		out += [f"- 💡 #{i.id} {i.title} (idea to approve)" for i in ideas]
	out += ["", "**In the pipeline**"]
	out += [f"- {stage}: {len(waiting(stage))}" for stage in PIPELINE]
	out += ["", "**Runs in the last 24 hours**"]
	runs = Counter(f"{r.get('station')} {r.get('result')}" for r in log if str(r.get("time", "")) >= since)
	out += [f"- {runs[k]} {k}" for k in sorted(runs)]
	return "\n".join(out) + "\n"


def _decided(tracker: Tracker, link: str) -> str | None:
	"""Why the proposal at `link` no longer waits at idea (closed, or moved on), or None while it waits, cannot be read or is
	another project's (the bots and their cards are shared by every project on the computer)."""
	number = link.rstrip("/").rsplit("/", 1)[-1]
	try:
		item = tracker.get(ItemId(number))
	except Unverified as e:
		print(f"factory: digest: Approve item for {link} stays: could not read the issue: {e}", file=sys.stderr)
		return None
	if item.url != link:
		print(f"factory: digest: Approve item for {link} stays: not an issue of this project", file=sys.stderr)
		return None
	if not item.open:
		return "Decided: the issue was closed."
	if "idea" not in item.stages:
		return f"Decided: the issue moved to {', '.join(sorted(item.stages)) or 'no stage'}."
	return None


def run(ctx: Context, tracker: Tracker, forge: Forge, args: list[str], now: datetime | None = None) -> int:
	if args:
		raise Usage("digest")
	thread = tracker.thread("digest")
	if thread is None:
		raise Die("no digest issue (label factory:digest): run factory/bin/setup-github.sh")
	now = now or clock.now()
	text = build(ctx, tracker, forge, clock.stamp(now - timedelta(days=1)), now.astimezone().strftime("%Y-%m-%d"))
	folder = ctx.state_dir / "digest"
	folder.mkdir(parents=True, exist_ok=True)
	(folder / f"{now.astimezone():%Y-%m-%d}.md").write_text(text, encoding="utf-8", newline="\n")
	tracker.comment(thread, text)
	print(text, end="")
	notify.sweep_approvals(lambda link: _decided(tracker, link))
	return 0
