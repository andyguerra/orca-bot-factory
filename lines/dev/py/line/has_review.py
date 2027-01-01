"""has-review: the Reviewer's precheck. Exit 0 when a review should run now, else 1. No model: it looks at the PRs at `review`
in queue order, up to the first that is ready for review (joins.py). Each one before it that conflicts with the newest base goes
back to its builder to be joined, unless MOST_ON_THEIR_WAY already are, the base is red, or a review run just picked it (#366).

With no PR ready it lets one slot pass for the joins sent since the last such wait, then has the first reviewed as it is.
Whatever cannot be read or written stops no review: the scheduler takes any exit but 0 for "no work". It moves PRs only while
it holds `joins.queue_lock`."""
from __future__ import annotations

from datetime import datetime

from factory import clock, host, runlog
from factory.context import Context
from factory.errors import Usage
from factory.ports import Change, CheckState, Forge, Refused, Tracker, Unverified, branch_item

from . import joins
from .next_pr import in_queue_order

MOST_ON_THEIR_WAY = 3  # more would conflict again while they wait, and new building would stand still
MOST_FILES = 20
HEADLINE = "### join · merge `main`, nothing else"  # the Builder step in PLAYBOOK knows the comment by it


def _unknown(ctx: Context, ref: str, why: object) -> None:
	try:
		runlog.append(ctx, "reviewer", ref, "join-unknown", "0", " ".join(str(why).split())[:300])
	except OSError:  # the review matters more than the line
		pass


def _comment(files: list[str]) -> str:
	shown = [f"- `{f}`" for f in files[:MOST_FILES]] + ([f"- and {len(files) - MOST_FILES} more"] if len(files) > MOST_FILES else [])
	return (f"{HEADLINE}\n\nThis PR conflicts with the newest `main`, so it is joined before its review. This is not a failed round: "
		"nobody has asked for a change.\n\nConflicting files:\n" + "\n".join(shown))


class _Joiner:
	"""Sends PRs of the queue to be joined, within the limits."""

	def __init__(self, ctx: Context, tracker: Tracker, forge: Forge, queue: joins.Queue, changes: list[Change], now: datetime):
		self.ctx, self.tracker, self.forge, self.queue, self.now = ctx, tracker, forge, queue, now
		self.on_their_way = queue.history.on_their_way(changes, now)
		self.base_red: bool | None = None

	def may_send(self, change: Change) -> bool:
		has_place = change.id in self.on_their_way or len(self.on_their_way) < MOST_ON_THEIR_WAY
		return has_place and not self.queue.history.just_picked(self.ctx, change.id, self.now) and not self._red(change)

	def _red(self, change: Change) -> bool:
		"""A check the base requires failed on its newest commit, so no join could pass its gate; also when that is unknown."""
		if self.base_red is None:
			try:
				checks = self.forge.required_checks(change.id, self.queue.base, self.ctx.cfg.get("FACTORY_BASE"))
				self.base_red = CheckState.FAILURE in checks.values()
			except Unverified as e:
				_unknown(self.ctx, "-", e)
				self.base_red = True
		return self.base_red

	def send(self, change: Change, files: list[str]) -> None:
		"""The run-log line goes first: it is the only record. Stopped after it, the PR is still at review and is reviewed as it
		is, with no second line or comment."""
		fresh = self.forge.get(change.id)
		if fresh.stages != {"review"} or fresh.head_sha != change.head_sha:
			return
		line = runlog.append(self.ctx, "stage", f"pr#{change.id}", joins.JOIN, "0",
			f"{change.head_sha} conflicts with {self.queue.base[:12]} in {len(files)} file(s)", self.now)
		self.queue.history.sent(change.id, change.head_sha, line["time"])
		self.on_their_way.add(change.id)
		self.forge.comment(change.id, _comment(files))
		self.forge.set_stage(change.id, "rework")
		item = branch_item(change.branch)
		if item is None:  # not here: Queue.to_join never joins such a branch
			return
		try:
			self.tracker.set_stage(item, "building")
		except Refused as e:  # the builder finds its work by the PR, and open-pr moves the issue again
			_unknown(self.ctx, f"pr#{change.id}", f"sent to be joined, but its issue did not move: {e}")


def _review_now(ctx: Context, tracker: Tracker, forge: Forge, changes: list[Change], waiting: list[Change], may_move: bool,
		now: datetime) -> bool:
	queue = joins.Queue(ctx, waiting)
	joiner = _Joiner(ctx, tracker, forge, queue, changes, now)
	for change in waiting:
		try:
			files = queue.to_join(change)
		except host.GitError as e:
			_unknown(ctx, f"pr#{change.id}", e)
			return True
		if not files:
			return True
		if may_move and joiner.may_send(change):
			joiner.send(change, files)
	if queue.history.unwaited:
		runlog.append(ctx, "reviewer", "-", joins.WAIT, "0", f"on their way: {', '.join(sorted(joiner.on_their_way)) or 'none'}", now)
		return False
	return True


def run(ctx: Context, tracker: Tracker, forge: Forge, args: list[str], now: datetime | None = None) -> int:
	if args:
		raise Usage("has-review")
	changes = forge.query()
	waiting = in_queue_order(ctx, "reviewer", tracker, [c for c in changes if "review" in c.stages])
	if not waiting:
		return 1
	try:
		with host.lock(joins.queue_lock(ctx)) as held:
			return 0 if _review_now(ctx, tracker, forge, changes, waiting, held, now or clock.now()) else 1
	except (host.GitError, OSError, ValueError, Unverified, Refused) as e:
		_unknown(ctx, "-", e)
		return 0
