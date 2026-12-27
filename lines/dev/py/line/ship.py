"""ship: the Shipper merges the changes at `approved`, one at a time, each only once its exact HEAD holds the newest base, the
gate is green on it and every check the base requires has passed. A HEAD that lacks the newest base gets it merged in by git
and goes through the gate first (#243). It never merges any other change.

The approved commit is the one QA's last `pass` verdict names, when review's last `pass` names it too, or names a commit it
only adds clean merges of the base to (`carried`) (#158); for a change labeled `qa:skip`, the one review's names. Setting
`approved` by hand cannot merge a HEAD that has no such verdicts. The merge itself is pinned to the commit that was checked:
if the HEAD moves midway, nothing merges.

Each look at a change (`Ship._look`) reads everything again and leads to one step. All the next run needs is on the forge, so a run
that was killed, a base that moved during the gate and a fresh start are one path.
"""
from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, MutableMapping

from factory import host, lease, notify, runlog
from factory.context import Context
from factory.errors import Die, Usage
from factory.ports import (ITEM_MARK, Change, CheckState, Comment, Forge, MergeResult, Refused, Tracker, Unverified,
	Verdict, branch_item, verdicts_in)
from factory.script_station import STOP_ENV

from . import combination, gate
from .next_pr import in_queue_order

SHA = re.compile(r"[0-9a-f]{40}")
MAX_CARRY_STEPS = 20
WAIT = 15            # seconds between two looks at a change that waits for the forge
REFUSED_FOR = 600    # seconds the forge may refuse the same merge before a person has to look
MARGIN = 120         # seconds ship stops before its supervisor would kill it, which counts as a failure
NO_STOP_TIME = 3600  # seconds a run may take when nothing says when it is stopped
TOO_SLOW = "Either something hangs, or the time limit of `shipper` in FACTORY_LEASE_TTL (factory/config.sh) is too short for this project"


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
		commit = _before_clean_merge(ctx, commit)
		if not commit:
			return False
	return steps > 0


def _before_clean_merge(ctx: Context, commit: str) -> str:
	"""The first parent of a commit that only merges the base in, as git does it alone; "" for any other commit."""
	def git(*args: str):
		return host.git(ctx.repo_root, *args)

	parents = git("rev-list", "--parents", "-n", "1", commit).stdout.split()
	if len(parents) != 3:  # not a 2-parent merge
		return ""
	_, first, second = parents
	if git("merge-base", "--is-ancestor", second, f"origin/{ctx.cfg.get('FACTORY_BASE')}").returncode:
		return ""
	made = git("merge-tree", "--write-tree", first, second)
	tree = made.stdout.splitlines()[:1]
	if made.returncode or not tree or tree[0] != git("rev-parse", f"{commit}^{{tree}}").stdout.strip():
		return ""
	return first


def _twelve(sha: str) -> str:
	return sha[:12]


@dataclass(frozen=True)
class Wait:
	"""Look at the change again a little later."""
	change: Change
	why: str
	refused: str = ""  # the HEAD and base the forge does not take, though ship finds nothing wrong; "" for a check still running


@dataclass(frozen=True)
class Gate:
	"""Run the gate on `commit`: the change's HEAD, or a combination made from it."""
	change: Change
	commit: str


class Ship:
	"""One run of `factory ship`: its time, and what it has to say at the end."""

	def __init__(self, ctx: Context, tracker: Tracker, forge: Forge, stop_at: float, in_chat: bool, now: Callable[[], float],
			sleep: Callable[[float], None]):
		self.ctx, self.tracker, self.forge = ctx, tracker, forge
		self.stop_at, self.in_chat, self.now, self.sleep = stop_at, in_chat, now, sleep
		self.base = ctx.cfg.get("FACTORY_BASE")
		self.troubles: list[str] = []      # what makes the run exit 1, which wakes the Medic
		self._slow = 0                     # the gates and waits begun so far: the first one had the whole run to itself
		self._longest = 0.0                # the longest a change took from its gate's start to its end
		self._gate_began: float | None = None
		self._carried: set[str] = set()    # the HEADs whose standing approval is said

	def ship(self, id: str) -> str:
		"""Take one approved change as far as it goes. Returns its line of output: `PR=<id> MERGED`, or `BLOCKED <why>`,
		`WAITING <why>` (it stays at `approved` for the next run) or `LEFT <why>`."""
		first = None                # whether this wait, or the gate whose push began it, is the run's first slow step; None before either
		refused, since = "", 0.0
		try:
			while True:
				step = self._look(id)
				if isinstance(step, Gate):
					step = self._gate(step)
				if step is None:
					first = self._slow == 1  # the required checks run since the gate's push, so they had the time of the gate too
					continue
				if isinstance(step, str):
					return step
				if self.in_chat:
					return self._not_in_a_chat(id, step.why)
				if first is None:
					first = self._slow == 0
					self._slow += 1
				if step.refused != refused:
					refused, since = step.refused, self.now()
				out_of_time = self.now() + WAIT > self.stop_at
				if refused and self.now() - since >= REFUSED_FOR:
					return self._block(step.change, "blocked:merge", "merge (conflict?)", f"PR #{id} {step.why}")
				if out_of_time and first and not refused:
					return self._block(step.change, "blocked:check-stuck", "check stuck", f"PR #{id} {step.why} for a whole run of ship. {TOO_SLOW}")
				if out_of_time:
					return self._waiting(id, step.why)
				self.sleep(WAIT)
		except combination.Trouble as e:
			self.troubles.append(f"PR #{id} was not tested: {e}")
			return self._waiting(id, f"not tested: {e}")
		finally:
			self._end_gate()

	def _look(self, id: str) -> str | Wait | Gate:
		"""Read the change, the base, the approval and the checks, and decide the one next step; a str ends the change's turn."""
		ctx, tracker, forge, base = self.ctx, self.tracker, self.forge, self.base
		change = forge.get(id)
		if change.state != "open" or change.stages != {"approved"}:
			return f"PR={id} LEFT no longer open and only at approved"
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
		others = [n for n in forge.closes(id) if n != named]
		if others:  # a closing word in the body, or an issue linked in the sidebar
			forge.set_stage(id, "needs-human")
			runlog.append(ctx, "shipper", ref, "blocked:closes-other")
			notify.needs_human(ctx, ref, id, f"merging this PR would also close {', '.join('#' + n for n in others)}, not only its item {named}; "
				"not merged, so no other issue is closed. Send it to rework: reword the summary, or unlink the issue in the PR's sidebar",
				link=own_link, title=own_title)
			return f"PR={id} BLOCKED merge would close another issue"
		sha = change.head_sha
		main = combination.newest_base(ctx)
		approved = approved_sha(ctx, forge, change, forge.comments(id))
		if approved != sha and not carried(ctx, forge, change, approved, sha):
			# Not counted as a `changes` round: the change just goes back to review to approve this HEAD.
			_to_review(tracker, forge, change)
			shown = _twelve(approved) or "(none: no SHA found in the verdict, or review and QA passed different commits)"
			forge.comment(id, f"→ **review**: current HEAD {_twelve(sha)} differs from the approved commit {shown}; "
				"not merged, this HEAD needs review/QA again.")
			runlog.append(ctx, "shipper", ref, "blocked:unapproved-head", "0", f"HEAD {_twelve(sha)} != approved {approved or 'none'}")
			return f"PR={id} BLOCKED head not approved"
		if host.git(ctx.repo_root, "cat-file", "-e", f"{sha}^{{commit}}").returncode:
			host.git(ctx.repo_root, "fetch", "-q", "origin", forge.fetch_ref(id))
		if not combination.holds(ctx, sha, main):
			made = combination.build(ctx, sha, main, change.branch)
			if made is None:
				return self._block(change, "blocked:merge", "merge (conflict)", f"PR #{id} could not be merged: it conflicts with {base}")
			return Gate(change, made)
		state = forge.check(sha)
		if state in (CheckState.NONE, CheckState.PENDING):  # pending: a gate that was killed, on this HEAD, leaves that
			return Gate(change, sha)
		if state == CheckState.FAILURE:
			return self._gate_failed(change, _failed_tests(combination.failure_log(ctx, sha)))
		required = forge.required_checks(id, sha, base)
		failed = [_code(n) for n, s in required.items() if s == CheckState.FAILURE]
		if failed:
			return self._block(change, "blocked:check-failed", "required check failed", f"a required check failed on PR #{id}'s HEAD, so it was not merged",
				f"not merged: the required check {', '.join(failed)} failed on {_twelve(sha)}.")
		running = [_code(n) for n, s in required.items() if s != CheckState.SUCCESS]
		if running:
			return Wait(change, f"waited for the required check {', '.join(running)}")
		if approved != sha and sha not in self._carried:
			self._carried.add(sha)
			forge.comment(id, f"HEAD {_twelve(sha)} is the approved commit {_twelve(approved)} plus clean merges of `{base}` only "
				"(merged by git, no hand edits): the approval stands; only the gate must be green on this HEAD.")
			runlog.append(ctx, "shipper", ref, "carried", "0", f"approved {_twelve(approved)} → HEAD {_twelve(sha)} (clean merge of {base})")
		if forge.merge(id, sha) != MergeResult.MERGED:  # only the commit that passed the gate: if the HEAD moved, the base stays as it was
			return Wait(change, "could not be merged (conflict?)", refused=f"{sha} {main}")
		runlog.append(ctx, "shipper", ref, "merged", "0", self._difference(sha))
		_close(ctx, tracker, change)
		return f"PR={id} MERGED"

	def _gate(self, step: Gate) -> str | Wait | None:
		"""Run the gate on the commit, in a folder of its own. None: look at the change again, whatever the gate said."""
		ctx, change = self.ctx, step.change
		id, head = change.id, change.head_sha
		if self.in_chat:
			return self._not_in_a_chat(id, "the gate has to run on it")
		self._end_gate()  # an earlier one of this change counts for what still fits
		if self._slow and self.stop_at - self.now() <= self._longest:
			return self._waiting(id, "too little time left in this run for its gate")
		if combination.tip(ctx, change.branch) != head:  # the forge still shows the old HEAD, or the branch is another repository's
			return Wait(change, "could not be tested: its HEAD is not what origin has as its branch", refused=head)
		first = self._slow == 0
		self._slow += 1
		self._gate_began = self.now()
		try:
			with combination.checkout(ctx, id, step.commit) as folder:
				done = gate.run_on(ctx, self.forge, folder, change.branch, over=head, limit=max(0, self.stop_at - self.now()))
		except gate.PushFailed as e:
			if combination.tip(ctx, change.branch) == head:
				raise combination.Trouble(str(e)) from e
			return None  # someone moved the branch meanwhile, and git refused the push
		if done.result in ("pass", "fail:verify"):
			return None
		if done.result == "stopped" and first:
			return self._block(change, "blocked:gate-timeout", "gate timeout", f"the gate on PR #{id} did not finish in a whole run of ship. {TOO_SLOW}")
		if done.result == "stopped":
			return self._waiting(id, "this run's time was up before its gate finished")
		if done.result == "fail:secret" and not all(_before_clean_merge(ctx, c) for c in done.commits):
			return self._gate_failed(change, "the secret scan stopped it")
		if done.result == "fail:secret":
			raise combination.Trouble(f"the secret scan found something that is already on {self.base}; see {done.log.name}")
		raise combination.Trouble(f"the gate ended with {done.result}; see {done.log.name}")

	def _end_gate(self) -> None:
		if self._gate_began is not None:
			self._longest = max(self._longest, self.now() - self._gate_began)
			self._gate_began = None

	def _gate_failed(self, change: Change, why: str) -> str:
		return self._block(change, "blocked:gate-not-green", "gate", f"the gate is not green on PR #{change.id}'s HEAD, so it was not merged",
			f"not merged, the gate failed on this PR together with the newest `{self.base}`: {why}.")

	def _block(self, change: Change, result: str, said: str, why: str, comment: str = "") -> str:
		self.forge.set_stage(change.id, "needs-human")
		runlog.append(self.ctx, "shipper", f"pr#{change.id}", result)
		link, title = notify.work_of(self.tracker, change)
		notify.needs_human(self.ctx, f"pr#{change.id}", change.item or change.id, why, link=link, title=title)
		if comment:
			self.forge.comment(change.id, f"→ **needs-human**: {comment}")
		return f"PR={change.id} BLOCKED {said}"

	def _waiting(self, id: str, why: str) -> str:
		runlog.append(self.ctx, "shipper", f"pr#{id}", "waiting", "0", why)
		return f"PR={id} WAITING {why}"

	def _not_in_a_chat(self, id: str, why: str) -> str:
		self.troubles.append("a chat cuts a run this long off, so ship tests and waits for nothing here: give the `ship` row of "
			"factory/stations.tsv the chain `script:-` and the task `ship`")
		return self._waiting(id, why)

	def _difference(self, sha: str) -> str:
		"""A note when what landed is not the tree the gate tested: the base moved in the last second before the merge."""
		if host.git(self.ctx.repo_root, "fetch", "-q", "origin", self.base).returncode:
			return ""
		landed, tested = (host.git(self.ctx.repo_root, "rev-parse", f"{c}^{{tree}}").stdout for c in (f"origin/{self.base}", sha))
		return "" if landed == tested else f"{self.base} now differs from the tested commit {_twelve(sha)}"


def _code(name: str) -> str:
	return f"`{name.replace('`', '')}`"


def _failed_tests(log: Path | None) -> str:
	"""What failed, for a comment anyone may read: names and the log's file name, never its text."""
	if log is None:
		return "its log is not on this computer"
	names = combination.failed_names(log)
	shown = ", ".join(_code(n) for n in names[:combination.MAX_NAMES])
	more = f" and {len(names) - combination.MAX_NAMES} more" if len(names) > combination.MAX_NAMES else ""
	return f"{shown}{more} (log `{log.name}`)" if names else f"its output names no test in a form ship knows, see the log `{log.name}`"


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


def run(ctx: Context, tracker: Tracker, forge: Forge, args: list[str], env: MutableMapping[str, str] = os.environ,
		now: Callable[[], float] = time.time, sleep: Callable[[float], None] = time.sleep) -> int:
	if args:
		raise Usage("ship")
	told = env.pop(STOP_ENV, "")  # out of the environment, or verify.sh and the tests it runs would inherit it
	stop_at = (float(told) if told else now() + NO_STOP_TIME) - MARGIN
	with host.lock(ctx.state_dir / "ship.lock") as held:
		if not held:
			raise Die("another `factory ship` is running, nothing done")
		combination.sweep(ctx)
		this = Ship(ctx, tracker, forge, stop_at, not told and lease.SESSION_ENV in env, now, sleep)
		for listed in in_queue_order(tracker, forge.query("approved")):
			print(this.ship(listed.id), flush=True)
	checkout = host.native_path(ctx.cfg.get("FACTORY_MAIN_CHECKOUT"))
	if checkout:
		host.git(checkout, "fetch", "-q", "origin")  # best effort: the team's own checkout follows the merges
	for trouble in dict.fromkeys(this.troubles):
		print(f"ship: {trouble}", flush=True)
	return 1 if this.troubles else 0
