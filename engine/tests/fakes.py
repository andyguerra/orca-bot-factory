"""Fakes for the scheduler's tests: an Orca that answers from memory and records what it was asked."""
from __future__ import annotations

from factory.orca import Result
from fake_orca import make_worktree


class FakeOrca:
	"""Same methods as factory.orca.Orca. `events` lists every call in order; tests may append their own marks to it."""

	def __init__(self):
		self.events: list[tuple] = []
		self.listing: dict | None = {"result": {"automations": []}}  # what `automations list` answers; None = the call fails
		self.runs: dict[str, tuple[str, str]] = {}                  # automation id -> (status, errorCode) of its latest run
		self.fail_create = False
		self.fail_remove = False
		self.created: list[dict] = []
		self.edited: list[tuple[str, dict]] = []
		self.removed: list[str] = []
		self.disabled: list[str] = []
		self.worktrees: list[dict] = []   # the arguments of each create_worktree call
		self.fail_worktree = ""           # when set, create_worktree fails with this message
		self._n = 0

	def automations(self) -> dict | None:
		self.events.append(("list",))
		return self.listing

	def last_run(self, id: str) -> tuple[str, str]:
		self.events.append(("runs", id))
		return self.runs.get(id, ("", ""))

	def create_worktree(self, **kw) -> tuple[str, str]:
		"""A real git worktree where Orca would put it (fake_orca.make_worktree); `fail_worktree` is Orca's refusal instead."""
		self.events.append(("create_worktree", kw["name"]))
		self.worktrees.append(kw)
		if self.fail_worktree:
			return "", self.fail_worktree
		return make_worktree(kw["repo"], kw["base"], kw["name"]).as_posix(), ""

	def remove(self, id: str) -> bool:
		self.events.append(("remove", id))
		self.removed.append(id)
		return not self.fail_remove

	def disable(self, id: str) -> Result:
		self.events.append(("disable", id))
		self.disabled.append(id)
		return Result(True, None, "")

	def create(self, **kw) -> Result:
		self.events.append(("create", kw["name"]))
		self.created.append(kw)
		if self.fail_create:
			return Result(False, None, "fake error")
		self._n += 1
		return Result(True, f"auto-{self._n}", "")

	def edit(self, id: str, **kw) -> Result:
		self.events.append(("edit", id))
		self.edited.append((id, kw))
		return Result(True, id, "")
