"""What a line needs from a tracker (where work items live) and a forge (where changes are reviewed and merged).

A line's commands talk only to these two ports; `trackers.load(ctx)` picks the adapters from config. Ids are opaque
strings: "123" on GitHub, "ABC-123" on Jira. A stage is one of the line's FACTORY_STAGES; every other label is a flag and
keeps its full name ("builder:opus", "qa:mouse-ok", "factory:feedback").
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum, IntEnum
from typing import Iterable, Mapping, NewType, Protocol

ItemId = NewType("ItemId", str)
ChangeId = NewType("ChangeId", str)

STAGE_PREFIX = "factory:"
ITEM_MARK = re.compile(r"<!-- factory:item=([A-Za-z0-9_-]+) -->")
CLOSES = re.compile(r"\b(?:closes|fixes|resolves)\s+#(\d+)", re.IGNORECASE)
DEPENDS_LINE = re.compile(r"depends on|phụ thuộc", re.IGNORECASE)  # "Phụ thuộc" is what older issues say
DEPENDENCY = re.compile(r"#(\d+)|\b([A-Z][A-Z0-9]*-\d+)\b")
BRANCH_ITEM = re.compile(r"factory/(\d+|[A-Z][A-Z0-9]*-\d+)-")  # claim names every factory branch factory/<item>-<slug>
VERDICT_MARK = re.compile(r"\A<!-- factory:([a-z]+):([a-z-]+)(?: sha=([0-9a-f]{40}))? -->")


class Unverified(Exception):
	"""A fact the caller needs could not be read (network, permissions, a missing item). Never treat it as a yes or a no."""


class Refused(Exception):
	"""A write that did not happen (network, permissions, a refusal). The item or change is as it was, or in an unknown state."""


class Priority(IntEnum):
	"""Where an item waits in the queue; the lower value goes first. Each tracker maps its own form to it (GitHub: the labels
	`priority:high` and `priority:low`); an item that says nothing is NORMAL."""
	HIGH = 0
	NORMAL = 1
	LOW = 2


@dataclass(frozen=True)
class Item:
	id: ItemId
	title: str
	body: str                  # Markdown
	stages: frozenset[str]     # normally one; a hand-made second stage label stays visible instead of being guessed away
	flags: frozenset[str]
	trusted: bool              # written by the owner (the adapter decides how to tell)
	open: bool
	url: str
	created_at: str            # exactly "YYYY-MM-DDTHH:MM:SSZ" (UTC): queue_key compares it as text across trackers, so an adapter normalizes
	priority: Priority
	is_change: bool = False    # the tracker numbers changes too, and this id is one (GitHub: a pull request)


@dataclass(frozen=True)
class Verdict:
	station: str
	result: str                # pass | changes | needs-human | noship | needs-mouse
	sha: str | None            # the change's HEAD when the verdict was given
	body: str                  # the whole comment, mark included


@dataclass(frozen=True)
class Change:
	id: ChangeId
	title: str
	body: str
	branch: str
	base: str                  # the branch it goes into
	head_sha: str
	stages: frozenset[str]
	flags: frozenset[str]
	item: ItemId | None        # from the body's item mark
	state: str                 # open | merged | closed
	created_at: str            # ISO 8601 UTC
	merged_at: str | None
	url: str


@dataclass(frozen=True)
class Comment:
	author: str
	body: str
	created_at: str
	url: str
	trusted: bool              # written by the account the factory runs as, or by the owner (the adapter decides how to tell)


class CheckState(str, Enum):
	SUCCESS = "success"
	FAILURE = "failure"
	PENDING = "pending"
	NONE = "none"


class MergeResult(str, Enum):
	MERGED = "merged"
	HEAD_MOVED = "head-moved"  # the change's HEAD is no longer the commit that was checked
	REFUSED = "refused"        # another target branch, conflict, branch protection, or any other refusal


def queue_key(item: Item) -> tuple:
	"""The order builders take items in, for every tracker: priority (high, normal, low), then oldest created, then the id,
	shorter first and then as text (so numbers go by value and "ABC-9" before "ABC-10"). The one place that owns it;
	`sorted(items, key=queue_key)`. `change_queue_key` puts changes in the same order."""
	return _queue_order(item.priority, item.created_at, item.id)


def change_queue_key(change: Change, priority: Priority) -> tuple:
	"""`queue_key` for a change waiting at a stage: its item's priority, then the change's own age and id."""
	return _queue_order(priority, change.created_at, change.id)


def _queue_order(priority: Priority, created_at: str, id: str) -> tuple:
	return (priority, created_at, len(id), id)


def verdicts_in(comments: Iterable[Comment]) -> list[Verdict]:
	"""Verdicts in comment order. Only a trusted comment that opens with the mark counts; a mark quoted inside another comment
	does not."""
	out = []
	for c in comments:
		m = c.trusted and VERDICT_MARK.match(c.body)
		if m:
			out.append(Verdict(m.group(1), m.group(2), m.group(3), c.body))
	return out


def item_in(body: str) -> ItemId | None:
	"""The item a change's body names: the factory's mark, else the first `Closes #N` (older changes have only that).
	The last mark counts: the factory writes it at the end, and the summary above it may quote another one."""
	marks = ITEM_MARK.findall(body)
	if marks:
		return ItemId(marks[-1])
	m = CLOSES.search(body)
	return ItemId(m.group(1)) if m else None


def branch_item(branch: str) -> ItemId | None:
	"""The item a factory branch names (`factory/12-fix-it`, `factory/ABC-7-fix-it`), or None for any other branch. The branch
	is the reliable source of the item: claim writes it, and a change's body can be edited by hand."""
	m = BRANCH_ITEM.match(branch)
	return ItemId(m.group(1)) if m else None


def item_of(change: Change) -> ItemId | None:
	"""The item a change belongs to: the one its branch names, or else the one its body names."""
	return branch_item(change.branch) or change.item


def dependencies_in(body: str, own: str = "") -> list[str]:
	"""Ids on the body's "Depends on" lines ("#12" or "ABC-7"), once each, in the order written. A mention on any other
	line is not a dependency, and neither is the item itself."""
	found: dict[str, None] = {}
	for line in body.splitlines():
		if DEPENDS_LINE.search(line):
			found.update(dict.fromkeys(a or b for a, b in DEPENDENCY.findall(line)))
	found.pop(own, None)
	return list(found)


class Tracker(Protocol):
	def get(self, id: ItemId) -> Item: ...                      # consistent read; raises Unverified
	# Open items at that stage (None: any) carrying every flag, in `queue_key` order; a consistent read, never a lagging search.
	def query(self, stage: str | None = None, flags: Iterable[str] = (), trusted_only: bool = True) -> list[Item]: ...
	def set_stage(self, id: ItemId, stage: str) -> None: ...    # idempotent; drops every other stage
	def set_flags(self, id: ItemId, add: Iterable[str] = (), remove: Iterable[str] = ()) -> None: ...
	def comment(self, id: ItemId, markdown: str) -> None: ...
	def comments(self, id: ItemId, since: str | None = None) -> list[Comment]: ...  # raises Unverified
	def create(self, title: str, body: str, flags: Iterable[str]) -> ItemId: ...  # a new open item with these labels
	def assign_owner(self, id: ItemId) -> None: ...
	def close(self, id: ItemId) -> None: ...                    # its done state; nothing when already closed
	def open_dependencies(self, id: ItemId) -> list[ItemId]: ...  # raises Unverified when any one cannot be read
	def thread(self, name: str) -> ItemId | None: ...           # a standing item: "digest", "liaison"


class Forge(Protocol):
	# None when the forge accepts the factory's sign-in; else why not, in its program's words, which may hold a token. It never
	# prompts, and takes `limit` seconds at most.
	def sign_in_error(self, limit: float) -> str | None: ...
	def get(self, id: ChangeId) -> Change: ...                  # raises Unverified
	def query(self, stage: str | None = None, flags: Iterable[str] = ()) -> list[Change]: ...  # open, oldest created first (ties: id)
	def find_open(self, branch: str) -> Change | None: ...
	def closes(self, id: ChangeId) -> list[str]: ...            # issues of its repository the forge closes on merge; raises Unverified
	# Every path the change adds, edits, deletes or renames (old and new name) at HEAD `sha`; raises Unverified, also for a list cut short.
	def files(self, id: ChangeId, sha: str) -> list[str]: ...
	def merged_since(self, since: str) -> list[Change]: ...
	def with_flag(self, flag: str) -> list[Change]: ...         # open or merged (not closed unmerged), any age
	def open(self, branch: str, base: str, title: str, body: str, item: ItemId, flags: Iterable[str]) -> ChangeId: ...
	def update_body(self, id: ChangeId, body: str, item: ItemId) -> None: ...  # names the item as `open` does
	def set_stage(self, id: ChangeId, stage: str) -> None: ...
	def set_flags(self, id: ChangeId, add: Iterable[str] = (), remove: Iterable[str] = ()) -> None: ...
	def take_flag(self, id: ChangeId, flag: str) -> bool: ...   # remove once; True only for the caller that removed it
	def comment(self, id: ChangeId, markdown: str) -> None: ...
	def comments(self, id: ChangeId) -> list[Comment]: ...                # raises Unverified
	def set_check(self, sha: str, state: CheckState, description: str) -> None: ...
	def check(self, sha: str) -> CheckState: ...
	# Every check the forge requires before `base` takes this commit of the change; one with no result yet is PENDING. Raises Unverified.
	def required_checks(self, id: ChangeId, sha: str, base: str) -> Mapping[str, CheckState]: ...
	def merge(self, id: ChangeId, expected_sha: str, base: str) -> MergeResult: ...  # only into `base`; squash, then delete the branch
	def fetch_ref(self, id: ChangeId) -> str: ...               # the git ref `git fetch origin <ref>` brings the HEAD with
