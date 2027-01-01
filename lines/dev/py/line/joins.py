"""Which PRs at `review` are ready for review, and which a builder should first join with the newest base (#366).

`has-review` sends PRs to be joined and `next-pr review` passes over them; both ask here. All they remember is in the run log,
so nothing else has to be set or cleaned up: `rework:join` (sent, the HEAD first in its note), `picked` (a review run took the
PR) and `joins-wait` (the station let one slot pass)."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

from factory import awake, clock, host, lease, runlog
from factory.context import Context
from factory.ports import Change, branch_item

from . import lane as lanes
from .verdict import WITH_NAVIGATOR

JOIN, PICKED, WAIT = "rework:join", "picked", "joins-wait"
MOST_JOINS = 2  # since the last review verdict; then the PR is reviewed as it is, so it can't circle
PLACE_LASTS = timedelta(hours=24)  # a join whose builder died gives its place back
FETCH_TIMEOUT = 20  # seconds; at most three fetches before a PR is taken, and Orca stops the scheduler's precheck at 120
REVIEWED = {"pass", "changes", "needs-human", "noship", "stuck", WITH_NAVIGATOR}
DROPPED = {"stale", "stale-sha", "item-unread"}  # a review run let go of its PR without a verdict


def queue_lock(ctx: Context) -> Path:
	"""Held while a review run picks its PR, and while `has-review` reads the queue and moves PRs out of it."""
	return ctx.state_dir / "review-queue.lock"


@dataclass
class History:
	"""What the run log says of the review queue, by PR number."""
	joins: dict[str, list[str]] = field(default_factory=dict)  # when each was sent, since its last review verdict
	heads: set[tuple[str, str]] = field(default_factory=set)   # (PR, HEAD) of every join ever sent
	picks: dict[str, str] = field(default_factory=dict)        # when a run took it, while that run may still work on it
	unwaited: bool = False                                     # a join was sent since the station last waited

	def sent(self, id: str, head: str, time: str) -> None:
		self.joins.setdefault(id, []).append(time)
		self.heads.add((id, head))
		self.unwaited = True

	def on_their_way(self, changes: list[Change], now: datetime) -> set[str]:
		since = clock.stamp(now - PLACE_LASTS)
		return {c.id for c in changes if c.stages & {"rework", "building", "review"} and self.joins.get(c.id, [""])[-1] >= since}

	def just_picked(self, ctx: Context, id: str, now: datetime) -> bool:
		"""A review run may still work on the PR, with or without its lease. As for a lease, the time counts from the
		computer's last return."""
		if id not in self.picks:
			return False
		back = datetime.fromtimestamp(awake.back(ctx.state_dir, int(now.timestamp())), timezone.utc)
		limit = timedelta(minutes=lease.ttl_minutes(ctx.cfg, "reviewer"))
		return max(self.picks[id], clock.stamp(back)) > clock.stamp(now - limit)


def history(ctx: Context) -> History:
	h = History()
	for r in runlog.read(ctx):
		station, result, time = r.get("station"), r.get("result"), str(r.get("time"))
		id = str(r.get("ref")).removeprefix("pr#")
		if result == WAIT:
			h.unwaited = False
		elif station == "stage" and result == JOIN:
			h.sent(id, str(r.get("note")).partition(" ")[0], time)
		elif station == "review" and result == PICKED:
			h.picks[id] = time
		elif station == "review" and result in REVIEWED | DROPPED:
			h.picks.pop(id, None)
			if result in REVIEWED:
				h.joins.pop(id, None)
	return h


class Queue:
	"""The review queue against the newest base. Raises GitError, OSError or ValueError when that, the run log or the station
	table cannot be read."""

	def __init__(self, ctx: Context, waiting: list[Change]):
		self.ctx = ctx
		self.history = history(ctx)
		self.lanes = {f"builder:{lane}" for lane in lanes.staffed(ctx)}
		self.base = host.fetch_base(ctx.repo_root, ctx.cfg.get("FACTORY_BASE"), FETCH_TIMEOUT)
		self._fetch(c.head_sha for c in waiting)

	def to_join(self, change: Change) -> list[str]:
		"""The files that conflict with the base; [] when the change is ready for review: it merges, it had its joins, or no
		builder could take it. Raises GitError when git cannot tell."""
		joined = len(self.history.joins.get(change.id, [])) >= MOST_JOINS or (change.id, change.head_sha) in self.history.heads
		if joined or not branch_item(change.branch) or not change.flags & self.lanes:
			return []
		self._fetch([change.head_sha])
		return conflicts(self.ctx.repo_root, change.head_sha, self.base)

	def _fetch(self, shas) -> None:
		missing = [s for s in shas if host.git(self.ctx.repo_root, "cat-file", "-e", f"{s}^{{commit}}").returncode]
		if missing:
			try:
				host.fetch_within(FETCH_TIMEOUT, self.ctx.repo_root, "--no-write-fetch-head", "origin", *missing)
			except host.GitTimeout:
				raise
			except host.GitError:  # one commit that origin does not give fails them all; `to_join` asks for each alone
				pass


def conflicts(repo: Path, head: str, base: str) -> list[str]:
	"""The files git cannot merge by itself, [] when there are none. Git also exits 1 for a commit it does not have, but then
	it names no file."""
	r = host.git(repo, "merge-tree", "--write-tree", "--name-only", "--no-messages", "-z", head, base)
	files = list(dict.fromkeys(r.stdout.split("\0")[1:-1]))
	if r.returncode == 0:
		return []
	if r.returncode != 1 or not files:
		raise host.GitError(f"git could not merge {base[:12]} into {head[:12]}: {r.stderr.strip()}")
	return files
