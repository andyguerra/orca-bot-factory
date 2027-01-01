"""escalate <item> "<reason>" [pr]: routing by outcome. Work stuck at builder:sonnet moves to builder:opus, once (never chosen up front by guessing).

With a PR: the PR goes to rework with the flag builder:opus, and Opus carries on from that branch.
No PR yet (the gate failed on new work): a branch with commits gets a rework PR for Opus; an empty branch sends the item back to ready for Opus.
Either way the checked-out branch's own commits are first scanned and pushed as the gate does it; when that fails, or a gate runs in
the workspace, the command fails and changes nothing. With the PR named in the command, nothing is pushed.
The branch, the PR's or the checked-out one, must name the item; else the command fails and changes nothing (#193).
Already opus: there is no higher tier; the command fails so the caller moves it to needs-human.
"""
from __future__ import annotations

import contextlib
from pathlib import Path

from factory import host, runlog
from factory.context import Context
from factory.errors import Die, Usage
from factory.ports import ChangeId, Forge, ItemId, Tracker, Unverified, branch_item

from . import gate, worktree
from . import lane as lanes

ESCALATED = ["builder:opus", "routed:escalated"]


def _commits_ahead(repo: Path, base: str, sha: str) -> int:
	"""How many commits `sha` adds to the `base` origin has now; the checkout's own origin/<base> can be older or newer."""
	if host.git(repo, "fetch", "-q", "origin", f"refs/heads/{base}").returncode != 0:
		raise Die(f"could not fetch origin/{base}: nothing was pushed or changed")
	return int(host.git(repo, "rev-list", "--count", f"FETCH_HEAD..{sha}", check=True).stdout)


def _change_for_branch(ctx: Context, forge: Forge, repo: Path, title: str, item: ItemId, why: str) -> str:
	"""The change of the checked-out branch, after pushing the branch's own commits: the open one, else a new one when the branch
	has such commits. "" for neither."""
	branch = worktree.branch(repo)
	if not branch:
		print("pushed nothing: the checkout has no commit")
		return ""
	found = forge.find_open(branch)
	base = worktree.base(ctx)
	sha = worktree.head(repo)
	own = branch != base and _commits_ahead(repo, base, sha) > 0
	if not own:
		print(f"pushed nothing: {branch} has no commits of its own")
	elif not gate.scan_and_push(ctx, repo, base, branch, sha):
		raise Die(f"the secret scan stopped {branch}: nothing was pushed or changed, issue {item} is not escalated")
	if found:
		return found.id
	if not own:
		return ""
	return forge.open(branch, base, title, f"Builder Sonnet did not finish ({why}); Opus continues on this branch.", item, ESCALATED)


def escalate(ctx: Context, tracker: Tracker, forge: Forge, item_id: str, why: str, pr: str = "", repo: Path | None = None) -> str:
	"""Hand the item to Opus. Returns the id of the change Opus continues on, "" when there is none (the item goes back to ready)."""
	try:
		repo = repo or worktree.top()
	except Die:  # no checkout to look at: nothing to push
		repo = None
	with gate.alone_in(ctx, repo) if repo else contextlib.nullcontext():
		return _escalate(ctx, tracker, forge, item_id, why, pr, repo)


def _escalate(ctx: Context, tracker: Tracker, forge: Forge, item_id: str, why: str, pr: str, repo: Path | None) -> str:
	item = tracker.get(ItemId(item_id))
	if pr:
		try:
			branch, where = forge.get(ChangeId(pr)).branch, f"PR #{pr}'s branch"
		except Unverified as e:
			raise Die(f"could not read PR #{pr}: {e}. Nothing changed, run again later.") from e
	else:
		branch, where = worktree.branch(repo) if repo else "", "the checked-out branch"
	named = branch_item(branch)
	no_work = not pr and branch in ("", worktree.base(ctx))  # no branch of work to continue: the item goes back to ready
	if named != item.id and not no_work:  # the PR would close the item the branch names, or be refused by ship
		raise Die(f"{where} {branch} names {f'item {named}' if named else 'no item'}, not {item.id}: no PR opened, nothing changed")
	lane = lanes.lane_of(item.flags)
	if lane != "sonnet":
		raise Die(f"issue {item.id} is already builder:{lane}, no higher tier")
	if pr:
		print("pushed nothing: the pull request was named, not the branch")
	elif not repo:
		print("pushed nothing: not run in a checkout")
	else:  # first: when the branch may not be pushed, nothing has changed yet
		pr = _change_for_branch(ctx, forge, repo, item.title, item.id, why)
	tracker.set_flags(item.id, add=ESCALATED, remove=["builder:sonnet"])
	if pr:
		size = lanes.size_of(item.flags)
		forge.set_flags(ChangeId(pr), add=[*ESCALATED, *([size] if size else [])], remove=["builder:sonnet"])
		forge.set_stage(ChangeId(pr), "rework")
		tracker.set_stage(item.id, "building")
	else:
		tracker.set_stage(item.id, "ready")
	tracker.comment(item.id, f"⬆️ Escalated from Builder Sonnet to Builder Opus: {why}")
	runlog.append(ctx, "builder-sonnet", f"issue#{item.id}", "escalated", "0", why)
	return pr


def run(ctx: Context, tracker: Tracker, forge: Forge, args: list[str]) -> int:
	if not 2 <= len(args) <= 3 or not args[0] or not args[1]:
		raise Usage('escalate <item> "<reason>" [pr]')
	pr = escalate(ctx, tracker, forge, args[0], args[1], args[2] if len(args) > 2 else "")
	print(f"ESCALATED issue={args[0]} pr={pr or 'none'}")
	return 0
