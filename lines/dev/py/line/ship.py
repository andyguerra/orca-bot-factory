"""ship: the Shipper merges the changes at `approved` when the gate is green on that exact HEAD. It never merges any other change.

The approved commit is the one QA's last `pass` verdict names, when review's last `pass` names it too, or names a commit it
only adds clean merges of the base to (`carried`) (#158); for a change labeled `qa:skip`, the one review's names. Setting
`approved` by hand cannot merge a HEAD that has no such verdicts. The merge itself is pinned to the commit that was checked:
if the HEAD moves midway, nothing merges.
"""
from __future__ import annotations

import re

from factory import host, notify, runlog
from factory.context import Context
from factory.errors import Usage
from factory.ports import (ITEM_MARK, Change, CheckState, Comment, Forge, MergeResult, Refused, Tracker, Unverified,
	Verdict, branch_item, verdicts_in)

from .next_pr import in_queue_order

SHA = re.compile(r"[0-9a-f]{40}")
MAX_CARRY_STEPS = 20


def last_pass(verdicts: list[Verdict], station: str) -> str:
	"""The SHA of the station's last `pass` verdict, or "" when there is none (or the last one names no SHA: an earlier pass
	never stands in for it)."""
	passes = [v for v in verdicts if v.station == station and v.result == "pass"]
	return passes[-1].sha or "" if passes else ""


def approved_sha(ctx: Context, forge: Forge, change: Change, comments: list[Comment]) -> str:
	"""The commit QA passed last, if review's last pass covers it (the same commit, or `carried` to it); review's alone with
	`qa:skip`; "" when there is none."""
	verdicts = verdicts_in(comments)
	review = last_pass(verdicts, "review")
	if "qa:skip" in change.flags:
		return review
	qa = last_pass(verdicts, "qa")
	return qa if review == qa or (qa and carried(ctx, forge, change, review, qa)) else ""


def carried(ctx: Context, forge: Forge, change: Change, approved: str, head: str) -> bool:
	"""A new HEAD that adds only clean merges of the base on top of the approved commit leaves the change's own work as it
	was, so the approval stands (owner's call on 30/11: 13 PRs went through review and QA again only because of a main
	merge). Any miss voids it:
	  - the approved commit is an ancestor of HEAD;
	  - every commit on the first-parent path from HEAD back to it is a merge of exactly 2 parents, the second on origin/<base>;
	  - each merge's tree equals the tree git makes by itself (`git merge-tree`): no conflicts, no hand edits in the merge;
	  - at most 20 such merges, and at least one.
	A rebase, a plain commit or a hand-edited merge needs a fresh review. The gate must still be green on the new HEAD."""
	if not SHA.fullmatch(approved):
		return False
	base = ctx.cfg.get("FACTORY_BASE")

	def git(*args: str):
		return host.git(ctx.repo_root, *args)

	git("fetch", "-q", "origin", forge.fetch_ref(change.id), base)  # best effort: what is already here may be enough
	if git("cat-file", "-e", f"{head}^{{commit}}").returncode or git("cat-file", "-e", f"{approved}^{{commit}}").returncode:
		return False
	if git("merge-base", "--is-ancestor", approved, head).returncode:
		return False
	commit, steps = head, 0
	while commit != approved:
		steps += 1
		if steps > MAX_CARRY_STEPS:
			return False
		parents = git("rev-list", "--parents", "-n", "1", commit).stdout.split()
		if len(parents) != 3:  # not a 2-parent merge
			return False
		_, first, second = parents
		if git("merge-base", "--is-ancestor", second, f"origin/{base}").returncode:
			return False
		made = git("merge-tree", "--write-tree", first, second)
		tree = made.stdout.splitlines()[:1]
		if made.returncode or not tree or tree[0] != git("rev-parse", f"{commit}^{{tree}}").stdout.strip():
			return False
		commit = first
	return steps > 0


def _twelve(sha: str) -> str:
	return sha[:12]


def ship_one(ctx: Context, tracker: Tracker, forge: Forge, change: Change, closes: list[str]) -> str:
	"""Decide one approved change; `closes` is what `Forge.closes` says of it. Returns its line of output: `PR=<id> MERGED`,
	or `PR=<id> BLOCKED <why>`."""
	base = ctx.cfg.get("FACTORY_BASE")
	id = change.id
	ref = f"pr#{id}"
	named = branch_item(change.branch)
	fix = ("Send it to rework: open-pr writes the description again" if named
		else "A person must fix the branch or the PR: open-pr refuses a branch that names no item")
	own_link, own_title = notify.own_work(change)
	if not ITEM_MARK.search(change.body):  # #40: after the merge nothing would move or close the item
		forge.set_stage(id, "needs-human")
		runlog.append(ctx, "shipper", ref, "blocked:no-item-mark")
		notify.needs_human(ctx, ref, id, f"PR has no factory:item mark; the item would be orphaned. {fix}", link=own_link, title=own_title)
		return f"PR={id} BLOCKED no item mark"
	if named != change.item:  # the branch names the item; a mark that names another would close the wrong one
		forge.set_stage(id, "needs-human")
		runlog.append(ctx, "shipper", ref, "blocked:item-mismatch")
		notify.needs_human(ctx, ref, id, f"PR's item mark names {change.item} but its branch {change.branch} names {named or 'no item'}; "
			f"not merged, so the wrong item is not closed. {fix}", link=own_link, title=own_title)
		return f"PR={id} BLOCKED item mark is not the branch's item"
	others = [n for n in closes if n != named]
	if others:  # a closing word in the body, or an issue linked in the sidebar
		forge.set_stage(id, "needs-human")
		runlog.append(ctx, "shipper", ref, "blocked:closes-other")
		notify.needs_human(ctx, ref, id, f"merging this PR would also close {', '.join('#' + n for n in others)}, not only its item {named}; "
			"not merged, so no other issue is closed. Send it to rework: reword the summary, or unlink the issue in the PR's sidebar",
			link=own_link, title=own_title)
		return f"PR={id} BLOCKED merge would close another issue"
	sha = change.head_sha
	approved = approved_sha(ctx, forge, change, forge.comments(id))
	if approved != sha and carried(ctx, forge, change, approved, sha):
		forge.comment(id, f"HEAD {_twelve(sha)} is the approved commit {_twelve(approved)} plus clean merges of `{base}` only "
			"(merged by git, no hand edits): the approval stands; only the gate must be green on this HEAD.")
		runlog.append(ctx, "shipper", ref, "carried", "0", f"approved {_twelve(approved)} → HEAD {_twelve(sha)} (clean merge of {base})")
		approved = sha
	if approved != sha:
		# Not counted as a `changes` round: the change just goes back to review to approve this HEAD.
		_to_review(tracker, forge, change)
		shown = _twelve(approved) or "(none: no SHA found in the verdict, or review and QA passed different commits)"
		forge.comment(id, f"→ **review**: current HEAD {_twelve(sha)} differs from the approved commit {shown}; "
			"not merged, this HEAD needs review/QA again.")
		runlog.append(ctx, "shipper", ref, "blocked:unapproved-head", "0", f"HEAD {_twelve(sha)} != approved {approved or 'none'}")
		return f"PR={id} BLOCKED head not approved"
	if forge.check(sha) != CheckState.SUCCESS:
		forge.set_stage(id, "needs-human")
		runlog.append(ctx, "shipper", ref, "blocked:gate-not-green")
		link, title = notify.work_of(tracker, change)
		notify.needs_human(ctx, ref, change.item or id, f"the gate is not green on PR #{id}'s HEAD, so it was not merged",
			link=link, title=title)
		return f"PR={id} BLOCKED gate"
	result = forge.merge(id, sha)  # only the commit that passed the gate: if the HEAD moved, the base stays as it was
	if result == MergeResult.MERGED:
		runlog.append(ctx, "shipper", ref, "merged")
		_close(ctx, tracker, change)
		return f"PR={id} MERGED"
	if result == MergeResult.HEAD_MOVED:
		_to_review(tracker, forge, change)
		try:
			now = _twelve(forge.get(id).head_sha)
		except Unverified:
			now = "(unreadable)"
		forge.comment(id, f"→ **review**: HEAD changed from {_twelve(sha)} to {now} after passing the gate; "
			"not merged, the new HEAD needs another look.")
		runlog.append(ctx, "shipper", ref, "blocked:head-changed")
		return f"PR={id} BLOCKED head changed"
	forge.set_stage(id, "needs-human")
	runlog.append(ctx, "shipper", ref, "blocked:merge")
	link, title = notify.work_of(tracker, change)
	notify.needs_human(ctx, ref, change.item or id, f"PR #{id} could not be merged (conflict?)", link=link, title=title)
	return f"PR={id} BLOCKED merge (conflict?)"


def _close(ctx: Context, tracker: Tracker, change: Change) -> None:
	"""Close the merged change's item: GitHub does it only through `Closes #N`, and a tracker like Jira never does."""
	try:
		tracker.close(change.item)
	except (Refused, Unverified) as e:
		note, flag = str(e), {}
		try:
			item = tracker.get(change.item)
			tracker.set_stage(item.id, "needs-human")  # #41 lowers a flag only when work leaves needs-human
			flag = {"link": item.url, "title": f"#{item.id}: {item.title}"}
		except (Refused, Unverified) as unmoved:
			note += f"; no Needs you flag, the item could not move to needs-human: {unmoved}"
		runlog.append(ctx, "shipper", f"issue#{change.item}", "item-not-closed", "0", note)  # the PR is done; its item waits
		why = f"PR #{change.id} merged, but its item {change.item} could not be closed: {e}"
		notify.needs_human(ctx, f"issue#{change.item}", change.item, why, **flag)


def _to_review(tracker: Tracker, forge: Forge, change: Change) -> None:
	forge.set_stage(change.id, "review")
	tracker.set_stage(change.item, "review")


def run(ctx: Context, tracker: Tracker, forge: Forge, args: list[str]) -> int:
	if args:
		raise Usage("ship")
	code = 0
	for listed in in_queue_order(tracker, forge.query("approved")):
		try:  # only these reads: a merge that raises Unverified may have merged, so it is never a skip
			change, closes = forge.get(listed.id), forge.closes(listed.id)
		except Unverified as e:
			runlog.append(ctx, "shipper", f"pr#{listed.id}", "skipped:unreadable", "0", str(e))
			print(f"PR={listed.id} SKIPPED {e}", flush=True)
			code = 1
			continue
		print(ship_one(ctx, tracker, forge, change, closes), flush=True)
	checkout = host.native_path(ctx.cfg.get("FACTORY_MAIN_CHECKOUT"))
	if checkout:
		host.git(checkout, "fetch", "-q", "origin")  # best effort: the team's own checkout follows the merges
	return code
