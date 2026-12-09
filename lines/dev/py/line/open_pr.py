"""open-pr <item>: opens the PR (or sends an existing PR back to review). Requires a green gate on HEAD.

The builder writes a reader summary to <state folder>/summary-<item>.md before calling it. Prints PR=<id>.
"""
from __future__ import annotations

from pathlib import Path

from factory import runlog
from factory.context import Context
from factory.errors import Die, Usage
from factory.ports import CheckState, Forge, ItemId, Tracker

from . import lane as lanes
from . import worktree

NO_SUMMARY = "(the Builder wrote no summary)"


def _summary(ctx: Context, item: str) -> str:
	try:
		return (ctx.state_dir / f"summary-{item}.md").read_text(encoding="utf-8", errors="replace").rstrip("\n")
	except OSError:
		return NO_SUMMARY


def open_pr(ctx: Context, tracker: Tracker, forge: Forge, item_id: str, repo: Path) -> str:
	"""Open the change for the checked-out branch (or take the one already open) and move it and its item to review."""
	sha = worktree.head(repo)
	if forge.check(sha) != CheckState.SUCCESS:
		raise Die(f"gate not green on {sha}; run factory gate")
	branch = worktree.branch(repo)
	item = tracker.get(ItemId(item_id))
	lane = lanes.lane_of(item.flags)
	found = forge.find_open(branch)
	if found:
		pr = found.id
	else:
		context = ctx.cfg.get("FACTORY_STATUS_CONTEXT") or "factory/checks"
		body = f"{_summary(ctx, item.id)}\n\n---\nBuilder·{lane} · gate `{context}` green on {sha[:12]}"
		pr = forge.open(branch, worktree.base(ctx), item.title, body, item.id, [f"builder:{lane}"])
	size = lanes.size_of(item.flags)
	if size:
		forge.set_flags(pr, add=[size])
	forge.set_stage(pr, "review")
	tracker.set_stage(item.id, "review")
	runlog.append(ctx, f"builder-{lane}", f"pr#{pr}", "opened")
	return pr


def run(ctx: Context, tracker: Tracker, forge: Forge, args: list[str]) -> int:
	if len(args) != 1 or not args[0]:
		raise Usage("open-pr <item>")
	print(f"PR={open_pr(ctx, tracker, forge, args[0], worktree.top())}")
	return 0
