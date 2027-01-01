"""ship: the Shipper merges the changes at `approved`, one at a time, each only once its exact HEAD holds the newest base, the
gate is green on it and every check the base requires has passed. A HEAD that lacks the newest base gets it merged in by git
and goes through the gate first (#243). It never merges any other change.

The approved commit is the one QA's last `pass` verdict names, when review's last `pass` names it too, or names a commit it
only adds clean merges of the base to (`carried`) (#158); for a change labeled `qa:skip`, the one review's names. Setting
`approved` by hand cannot merge a HEAD that has no such verdicts, nor a change to protected files without the owner's own
approval of that commit (protected.py). The merge itself is pinned to the commit that was checked:
if the HEAD moves midway, nothing merges. A change that goes into another branch than the base is not merged either (#387).

Each look at a change (`Ship._look`) reads everything again and leads to one step. All the next run needs is on the forge, so a run
that was killed, a base that moved during the gate and a fresh start are one path.

A merge the Medic can unblock (a conflict, a gate or required check that failed, another target branch) stays at `approved`: its
run-log line wakes the Medic and the next run tries again. The MAX_TRIES-th block in a row goes to the Navigator's bot (#353); the owner is alerted only when
that message cannot be sent, and of a gate or check that hangs for a whole run, which would hold up the changes behind it.
"""
from __future__ import annotations

import hashlib
import http.client
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, MutableMapping, TypeVar

from factory import host, lease, notify, runlog
from factory.context import Context
from factory.errors import Die, Usage
from factory.ports import (ITEM_MARK, Change, ChangeId, CheckState, Comment, Forge, ItemId, MergeResult, Refused, Tracker,
	Unverified, Verdict, branch_item, verdicts_in)
from factory.script_station import STOP_ENV

from . import combination, gate, protected
from .next_pr import in_queue_order
from .verdict import STAGED, WITH_NAVIGATOR

T = TypeVar("T")
SHA = re.compile(r"[0-9a-f]{40}")
MAX_CARRY_STEPS = 20
MAX_TRIES = 6  # about three hours of ship runs
RETRIED = {  # the blocks the Medic can solve, by their run-log result, in words
	"blocked:merge": "it conflicts with the base branch, or GitHub refused the merge",
	"blocked:gate-not-green": "the gate is not green on it together with the newest base",
	"blocked:check-failed": "a check that the base branch requires failed",
	"blocked:wrong-base": "it does not go into the base branch",
}
WAIT = 15            # seconds between two looks at a change that waits for the forge
REFUSED_FOR = 600    # seconds the forge may refuse the same merge before it counts as blocked
MARGIN = 120         # seconds ship stops before its supervisor would kill it, which counts as a failure
SECRET = "the secret scan stopped it"
NO_STOP_TIME = 3600  # seconds a run may take when nothing says when it is stopped
TOO_SLOW = "Either something hangs, or the time limit of `shipper` in the setting FACTORY_LEASE_TTL is too short for this project"
# What a tracker's write raises, besides Refused, when the answer is cut off, is not JSON or lacks a field (`writes` in github.py).
NOT_UNDERSTOOD = (http.client.HTTPException, ValueError, LookupError, TypeError, AttributeError)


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


def _tries(ctx: Context, ref: str) -> int | None:
	"""How many times in a row the change was blocked, this time included: since its last verdict or `factory stage` move, in
	the order of the run log. None when the log cannot be read."""
	tries = 1
	try:
		for r in runlog.read(ctx):
			if r.get("ref") != ref:
				continue
			if r.get("station") == "stage" or (r.get("station") in STAGED and r.get("outcome") != "stale"):
				tries = 1
			elif r.get("station") == "shipper" and r.get("result") in RETRIED:
				tries += 1
	except (OSError, UnicodeDecodeError):
		return None
	return tries


def _blocked(ctx: Context, tracker: Tracker, forge: Forge, change: Change, comments: list[Comment], result: str, why: str) -> None:
	"""A block the Medic can solve: log it and leave the change at `approved`, or hand it over at the MAX_TRIES-th in a row. A
	log that cannot be read counts as that one: too early is better than never."""
	ref = f"pr#{change.id}"
	tries = _tries(ctx, ref)
	if tries is not None and tries < MAX_TRIES:
		runlog.append(ctx, "shipper", ref, result, "0", why)
		return
	forge.set_stage(change.id, "needs-human")  # not its item: the Navigator moves only the PR on
	bot = ctx.cfg.get("FACTORY_NAVIGATOR_BOT")
	shown = str(tries or "unknown")
	try:
		untold = _tell_navigator(ctx, tracker, change, comments, bot, result, shown)
	except Exception as e:  # noqa: BLE001 the PR is already stopped: whatever failed, the owner hears of it instead
		untold = f"{type(e).__name__}: {e}"
	if untold:
		try:
			link, title = notify.work_of(tracker, change)
		except Exception:  # noqa: BLE001 the read that kept the message from going out can fail here again
			link, title = notify.own_work(change)
		notify.needs_human(ctx, ref, change.item or change.id, f"PR #{change.id} is approved but could not be merged: "
			f"{RETRIED[result]}. It waits for a decision, and nobody could be told: {untold}", link=link, title=title)
	note = f"{result}, try {shown}; " + (f"could not tell {bot}: {untold}" if untold else f"told {bot}")
	# Last: a log that could not be read may refuse the line too, and by now somebody has been told.
	runlog.append(ctx, "shipper", ref, "stuck" if untold else WITH_NAVIGATOR, "0", note)


def _tell_navigator(ctx: Context, tracker: Tracker, change: Change, comments: list[Comment], bot: str, result: str, tries: str) -> str:
	"""Hand the blocked change to the Navigator's bot. Returns "" when the message was sent, else why not."""
	last = next((c.url for c in reversed(comments) if c.trusted), change.url)
	times = f"{tries} times" if tries.isdigit() else "(tries unknown: the run log could not be read)"
	return notify.hand_over(bot, f"PR {change.id} could not be merged {times}",
		f"Project {ctx.cfg.get('FACTORY_REPO')}. This approved PR could not be merged and waits at needs-human for you, the Navigator.\n\n"
		f"PR: {change.url}\nIssue: {notify.work_of(tracker, change)[0]}\nBlock: {result}, {RETRIED[result]}\nTries: {tries}\n"
		f"Last comment: {last}\n\n"
		"What to do: factory/PLAYBOOK.md, Navigator, \"A PR that could not be merged\". The owner was not alerted.\n")


@dataclass(frozen=True)
class Seen:
	"""What one look at a change read."""
	change: Change
	item: ItemId  # the one its merge closes
	comments: list[Comment]
	main: str  # the base's newest commit

	def mark(self, about: str) -> str:
		"""What tells ship's comment `about` this HEAD and base from the one about another. A hash: the comment on a secret names no commit."""
		return f"<!-- {hashlib.sha256(f'{self.change.head_sha} {self.main} {about}'.encode()).hexdigest()[:16]} -->"

	def said(self, about: str) -> bool:
		return any(c.trusted and self.mark(about) in c.body for c in self.comments)


@dataclass(frozen=True)
class Wait:
	"""Look at the change again a little later."""
	seen: Seen
	why: str
	refused: str = ""  # the HEAD and base the forge does not take, though ship finds nothing wrong; "" for a check still running


@dataclass(frozen=True)
class Gate:
	"""Run the gate on `commit`: the change's HEAD, or a combination made from it."""
	seen: Seen
	commit: str


class Unreadable(Exception):
	"""The forge did not give the change's details or what it closes. The change is not at fault."""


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

	def ship(self, id: ChangeId) -> str:
		"""Take one approved change as far as it goes. Returns its line of output: `PR=<id> MERGED`, or `BLOCKED <why>`,
		`WAITING <why>` or `SKIPPED <why>` (it stays at `approved` for the next run), or `LEFT <why>`."""
		first = None                # whether this wait, or the gate whose push began it, is the run's first slow step; None before either
		refused, since = "", 0.0
		try:
			while True:
				step: str | Wait | Gate | None = self._look(id)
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
					return self._try_later(step.seen, "blocked:merge", "merge (conflict?)", step.why)
				if out_of_time and first and not refused:
					return self._block(step.seen.change, "blocked:check-stuck", "check stuck", f"PR #{id} {step.why} for a whole run of ship. {TOO_SLOW}")
				if out_of_time:
					return self._waiting(id, step.why)
				self.sleep(WAIT)
		except combination.Trouble as e:
			self.troubles.append(f"PR #{id} was not tested: {e}")
			return self._waiting(id, f"not tested: {e}")
		except Unreadable as e:
			self.troubles.append(f"PR #{id} could not be read: {e}")
			runlog.append(self.ctx, "shipper", f"pr#{id}", "skipped:unreadable", "0", str(e))
			return f"PR={id} SKIPPED {e}"
		finally:
			self._end_gate()

	def _look(self, id: ChangeId) -> str | Wait | Gate:
		"""Read the change, the base, the approval and the checks, and decide the one next step; a str ends the change's turn."""
		ctx, forge = self.ctx, self.forge
		change = _read(forge.get, id)
		if change.state != "open" or change.stages != {"approved"}:
			return f"PR={id} LEFT no longer open and only at approved"
		if change.base != self.base:
			return self._wrong_base(change)
		item, wrong = self._item_to_close(change)
		if item is None:
			return wrong
		sha = change.head_sha
		seen = Seen(change, item, forge.comments(id), combination.newest_base(ctx))
		approved = approved_sha(ctx, forge, change, seen.comments)
		if approved != sha and not carried(ctx, forge, change, approved, sha):
			return self._back_to_review(change, item, approved)
		held = self._waits_for_owner(seen, approved)
		if held:
			return held
		if host.git(ctx.repo_root, "cat-file", "-e", f"{sha}^{{commit}}").returncode:
			host.git(ctx.repo_root, "fetch", "-q", "origin", forge.fetch_ref(id))
		if not combination.holds(ctx, sha, seen.main):
			made = combination.build(ctx, sha, seen.main, change.branch)
			if made is None:
				return self._try_later(seen, "blocked:merge", "merge (conflict)", f"it conflicts with {self.base}")
			return Gate(seen, made)
		state = forge.check(sha)
		if state in (CheckState.NONE, CheckState.PENDING):  # pending: a gate that was killed, on this HEAD, leaves that
			return Gate(seen, sha)
		if state == CheckState.FAILURE:
			return self._gate_failed(seen, _failed_tests(combination.failure_log(ctx, sha)))
		return self._required(seen) or self._merge(seen, approved)

	def _wrong_base(self, change: Change) -> str:
		"""The gate tests a change with the base, and the forge would merge it into another branch."""
		comments = self.forge.comments(change.id)
		text = (f"not merged: this PR goes into {_code(change.base)}, not {_code(self.base)}. Put it right with "
			f"`gh pr edit {change.id} -R {self.ctx.cfg.get('FACTORY_REPO')} --base {self.base}`; the next run of ship goes on by itself.")
		if not any(c.trusted and c.body.strip() == text for c in comments):  # not `_say_once`, which says it again when the base moves
			self.forge.comment(change.id, text)
		_blocked(self.ctx, self.tracker, self.forge, change, comments, "blocked:wrong-base", f"goes into {change.base}, not {self.base}")
		return f"PR={change.id} BLOCKED wrong base"

	def _item_to_close(self, change: Change) -> tuple[ItemId | None, str]:
		"""(the item its branch names, ""), or (None, the change's line of output) when its merge would close another item, or none."""
		ctx, forge, id, ref = self.ctx, self.forge, change.id, f"pr#{change.id}"
		named = branch_item(change.branch)
		fix = ("Send it to rework: open-pr writes the description again" if named
			else "A person must fix the branch or the PR: open-pr refuses a branch that names no item")
		own_link, own_title = notify.own_work(change)
		if not ITEM_MARK.search(change.body):  # #40: after the merge nothing would move or close the item
			forge.set_stage(id, "needs-human")
			runlog.append(ctx, "shipper", ref, "blocked:no-item-mark")
			notify.needs_human(ctx, ref, id, f"PR has no factory:item mark; the item would be orphaned. {fix}", link=own_link, title=own_title)
			return None, f"PR={id} BLOCKED no item mark"
		if named is None or named != change.item:  # the branch names the item; a mark that names another would close the wrong one
			forge.set_stage(id, "needs-human")
			runlog.append(ctx, "shipper", ref, "blocked:item-mismatch")
			notify.needs_human(ctx, ref, id, f"PR's item mark names {change.item} but its branch {change.branch} names {named or 'no item'}; "
				f"not merged, so the wrong item is not closed. {fix}", link=own_link, title=own_title)
			return None, f"PR={id} BLOCKED item mark is not the branch's item"
		others = [n for n in _read(forge.closes, id) if n != named]
		if others:  # a closing word in the body, or an issue linked in the sidebar
			forge.set_stage(id, "needs-human")
			runlog.append(ctx, "shipper", ref, "blocked:closes-other")
			notify.needs_human(ctx, ref, id, f"merging this PR would also close {', '.join('#' + n for n in others)}, not only its item {named}; "
				"not merged, so no other issue is closed. Send it to rework: reword the summary, or unlink the issue in the PR's sidebar",
				link=own_link, title=own_title)
			return None, f"PR={id} BLOCKED merge would close another issue"
		return named, ""

	def _waits_for_owner(self, seen: Seen, approved: str) -> str | Wait:
		"""The change's line of output when only the owner can approve it and has not approved this commit; "" when it may go on."""
		change = seen.change
		why = protected.why_held(self.ctx, self.forge, change)
		if not why:
			return ""
		try:
			if protected.owner_approved(change, approved):
				return ""
		except Unverified as e:  # the owner may have approved it: asking again would be wrong, and so would merging
			self.troubles.append(f"PR #{change.id} needs the owner's approval, which could not be read: {e}")
			return self._waiting(change.id, f"the owner's approval could not be read: {e}")
		if _read(self.forge.get, change.id).head_sha != change.head_sha:  # GitHub may show the old HEAD for a while after ship's own push
			return Wait(seen, "got a new HEAD while its files were read")
		self.forge.set_stage(change.id, "needs-human")
		runlog.append(self.ctx, "shipper", f"pr#{change.id}", "blocked:protected", "0", why)
		protected.ask_owner(self.ctx, self.forge, change, approved, why)
		return f"PR={change.id} BLOCKED only the owner can approve it"

	def _back_to_review(self, change: Change, item: ItemId, approved: str) -> str:
		"""Not counted as a `changes` round: the change just goes back to review to approve this HEAD."""
		id, sha = change.id, change.head_sha
		_to_review(self.tracker, self.forge, id, item)
		shown = _twelve(approved) or "(none: no SHA found in the verdict, or review and QA passed different commits)"
		self.forge.comment(id, f"→ **review**: current HEAD {_twelve(sha)} differs from the approved commit {shown}; "
			"not merged, this HEAD needs review/QA again.")
		runlog.append(self.ctx, "shipper", f"pr#{id}", "blocked:unapproved-head", "0", f"HEAD {_twelve(sha)} != approved {approved or 'none'}")
		return f"PR={id} BLOCKED head not approved"

	def _required(self, seen: Seen) -> str | Wait | None:
		"""What the checks the base requires ask for; None when all of them passed on the HEAD."""
		id, sha = seen.change.id, seen.change.head_sha
		required = self.forge.required_checks(id, sha, self.base)
		failed = [_code(n) for n, s in required.items() if s == CheckState.FAILURE]
		if failed:
			self._say_once(seen, "check", f"not merged: the required check {', '.join(failed)} failed on {_twelve(sha)}.")
			return self._try_later(seen, "blocked:check-failed", "required check failed", f"{', '.join(failed)} failed")
		running = [_code(n) for n, s in required.items() if s != CheckState.SUCCESS]
		return Wait(seen, f"waited for the required check {', '.join(running)}") if running else None

	def _merge(self, seen: Seen, approved: str) -> str | Wait:
		ctx, forge, id, sha = self.ctx, self.forge, seen.change.id, seen.change.head_sha
		if approved != sha:
			stands = (f"HEAD {_twelve(sha)} is the approved commit {_twelve(approved)} plus clean merges of `{self.base}` only "
				"(merged by git, no hand edits): the approval stands; only the gate must be green on this HEAD.")
			if not any(c.trusted and c.body.strip() == stands for c in seen.comments):  # once per commit: a blocked PR comes by again
				forge.comment(id, stands)
				runlog.append(ctx, "shipper", f"pr#{id}", "carried", "0", f"approved {_twelve(approved)} → HEAD {_twelve(sha)} (clean merge of {self.base})")
		if forge.merge(id, sha, self.base) != MergeResult.MERGED:  # only the commit that passed the gate: if the HEAD moved, the base stays as it was
			return Wait(seen, "could not be merged (conflict?)", refused=f"{sha} {seen.main}")
		runlog.append(ctx, "shipper", f"pr#{id}", "merged", "0", self._difference(sha))
		_close(ctx, self.tracker, seen.change, seen.item)
		return f"PR={id} MERGED"

	def _gate(self, step: Gate) -> str | Wait | None:
		"""Run the gate on the commit, in a folder of its own. None: look at the change again, whatever the gate said."""
		ctx, seen, change = self.ctx, step.seen, step.seen.change
		id, head = change.id, change.head_sha
		if seen.said(SECRET):  # nothing was pushed then, so only this comment tells that the same commits were already scanned
			return self._gate_failed(seen, SECRET)
		if self.in_chat:
			return self._not_in_a_chat(id, "the gate has to run on it")
		self._end_gate()  # an earlier one of this change counts for what still fits
		if self._slow and self.stop_at - self.now() <= self._longest:
			return self._waiting(id, "too little time left in this run for its gate")
		if combination.tip(ctx, change.branch) != head:  # the forge still shows the old HEAD, or the branch is another repository's
			return Wait(seen, "could not be tested: its HEAD is not what origin has as its branch", refused=head)
		first = self._slow == 0
		self._slow += 1
		self._gate_began = self.now()
		try:
			with combination.checkout(ctx, id, step.commit) as folder:
				done = gate.run_on(ctx, self.forge, folder, change.branch, over=head, limit=max(0, self.stop_at - self.now()))
		except gate.PushFailed as e:
			if combination.tip(ctx, change.branch) == head:
				raise combination.Trouble(str(e)) from e
			return None  # someone moved the branch meanwhile, and git refused
		except host.GitError as e:
			raise combination.Trouble(str(e)) from e
		if done.result in ("pass", "fail:verify", "fail:settings"):
			return None
		if done.result == "stopped" and first:
			return self._block(change, "blocked:gate-timeout", "gate timeout", f"the gate on PR #{id} did not finish in a whole run of ship. {TOO_SLOW}")
		if done.result == "stopped":
			return self._waiting(id, "this run's time was up before its gate finished")
		if done.result == "fail:secret" and not all(_before_clean_merge(ctx, c) for c in done.commits):
			return self._gate_failed(seen, SECRET)
		if done.result == "fail:secret":
			raise combination.Trouble(f"the secret scan found something that is already on {self.base}; see {done.log.name}")
		raise combination.Trouble(f"the gate ended with {done.result}; see {done.log.name}")

	def _end_gate(self) -> None:
		if self._gate_began is not None:
			self._longest = max(self._longest, self.now() - self._gate_began)
			self._gate_began = None

	def _gate_failed(self, seen: Seen, why: str) -> str:
		self._say_once(seen, SECRET if why == SECRET else "gate", f"not merged: the gate failed on this PR together with the newest `{self.base}`: {why}.")
		return self._try_later(seen, "blocked:gate-not-green", "gate", why)

	def _say_once(self, seen: Seen, about: str, text: str) -> None:
		"""Comment, unless ship did so `about` the same HEAD and base: a blocked PR comes by at every run."""
		if not seen.said(about):
			self.forge.comment(seen.change.id, f"{text}\n\n{seen.mark(about)}")

	def _try_later(self, seen: Seen, result: str, said: str, why: str) -> str:
		"""A block the Medic can solve: the change stays at `approved` until the MAX_TRIES-th in a row."""
		_blocked(self.ctx, self.tracker, self.forge, seen.change, seen.comments, result, why)
		return f"PR={seen.change.id} BLOCKED {said}"

	def _block(self, change: Change, result: str, said: str, why: str) -> str:
		"""Something hangs, and at `approved` it would hold up every change behind it: the owner is asked."""
		self.forge.set_stage(change.id, "needs-human")
		runlog.append(self.ctx, "shipper", f"pr#{change.id}", result)
		link, title = notify.work_of(self.tracker, change)
		notify.needs_human(self.ctx, f"pr#{change.id}", change.item or change.id, why, link=link, title=title)
		return f"PR={change.id} BLOCKED {said}"

	def _waiting(self, id: str, why: str) -> str:
		runlog.append(self.ctx, "shipper", f"pr#{id}", "waiting", "0", why)
		return f"PR={id} WAITING {why}"

	def _not_in_a_chat(self, id: str, why: str) -> str:
		self.troubles.append("a chat cuts a run this long off, so ship tests and waits for nothing here: give the `ship` row of "
			"the station table the chain `script:-` and the task `ship`")
		return self._waiting(id, why)

	def _difference(self, sha: str) -> str:
		"""A note when what landed is not the tree the gate tested: the base moved in the last second before the merge."""
		if host.git(self.ctx.repo_root, "fetch", "-q", "origin", self.base).returncode:
			return ""
		landed, tested = (host.git(self.ctx.repo_root, "rev-parse", f"{c}^{{tree}}").stdout for c in (f"origin/{self.base}", sha))
		return "" if landed == tested else f"{self.base} now differs from the tested commit {_twelve(sha)}"


def _read(read: Callable[[ChangeId], T], id: ChangeId) -> T:
	try:
		return read(id)
	except Unverified as e:
		raise Unreadable(str(e)) from e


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


def _close(ctx: Context, tracker: Tracker, change: Change, item_id: ItemId) -> None:
	"""Close the merged change's item: GitHub does it only through `Closes #N`, and a tracker like Jira never does."""
	try:
		tracker.close(item_id)
	except (Refused, Unverified) as e:
		note, flag = str(e), {}
		try:
			item = tracker.get(item_id)
			tracker.set_stage(item.id, "needs-human")  # #41 lowers a flag only when work leaves needs-human
			flag = {"link": item.url, "title": f"#{item.id}: {item.title}"}
		except (Refused, Unverified, *NOT_UNDERSTOOD) as unmoved:  # the PR is merged: the owner still hears of the open item (#187)
			note += f"; no Needs you flag, the item could not move to needs-human: {type(unmoved).__name__}: {unmoved}"
		runlog.append(ctx, "shipper", f"issue#{item_id}", "item-not-closed", "0", note)  # the PR is done; its item waits
		why = f"PR #{change.id} merged, but its item {item_id} could not be closed: {e}"
		notify.needs_human(ctx, f"issue#{item_id}", item_id, why, **flag)


def _to_review(tracker: Tracker, forge: Forge, id: ChangeId, item_id: ItemId) -> None:
	forge.set_stage(id, "review")
	tracker.set_stage(item_id, "review")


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
		for listed in in_queue_order(ctx, "shipper", tracker, forge.query("approved")):
			print(this.ship(listed.id), flush=True)
	checkout = host.native_path(ctx.cfg.get("FACTORY_MAIN_CHECKOUT"))
	if checkout:
		host.git(checkout, "fetch", "-q", "origin")  # best effort: the team's own checkout follows the merges
	for trouble in dict.fromkeys(this.troubles):
		print(f"ship: {trouble}", flush=True)
	return 1 if this.troubles else 0
