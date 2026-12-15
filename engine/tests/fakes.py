"""Fakes for the scheduler's tests: an Orca that answers from memory and records what it was asked."""
from __future__ import annotations

import subprocess
from pathlib import Path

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
		self.children: dict[str, list[str]] = {}  # workspace path (posix) -> ids of its worker workspaces, as `worktree show` lists them
		self.removed_worktrees: list[str] = []    # the path of each workspace remove_worktree removed
		self.fail_rm = ""                         # when set, remove_worktree refuses with this message
		self.agent_states: dict[str, list[str]] = {}  # workspace path (posix) -> the states of its agents, as `worktree ps` shows them
		self.owners: dict[str, dict] = {}         # workspace path (posix) -> its botOwner, as `worktree list` shows it
		self.fail_list = False                    # when set, `worktree list` does not answer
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

	@staticmethod
	def id_of(path: Path) -> str:
		"""A workspace id the way Orca writes one: <repo id>::<path>."""
		return f"fake::{path.as_posix()}"

	def worktree(self, selector: str) -> dict | None:
		"""Orca's record of an existing folder, selected by `path:<path>` or `id:<id_of(path)>`."""
		self.events.append(("show_worktree", selector))
		kind, _, value = selector.partition(":")
		path = value.partition("::")[2] if kind == "id" else value
		if not Path(path).is_dir():
			return None
		return {"id": self.id_of(Path(path)), "path": path, "childWorktreeIds": self.children.get(path, [])}

	def list_worktrees(self, repo: str) -> list[dict] | None:
		"""Orca's list of the repo's workspaces: each git worktree, with its parent from `children` and its owner from
		`owners`."""
		self.events.append(("list_worktrees", repo))
		if self.fail_list:
			return None
		key = lambda p: Path(p).resolve().as_posix()
		parent = {key(c.partition("::")[2]): self.id_of(Path(p)) for p, ids in self.children.items() for c in ids}
		owners = {key(p): o for p, o in self.owners.items()}
		porcelain = subprocess.run(["git", "-C", repo, "worktree", "list", "--porcelain"], capture_output=True, text=True).stdout
		paths = [key(line[len("worktree "):]) for line in porcelain.splitlines() if line.startswith("worktree ")]
		return [{"id": self.id_of(Path(p)), "path": p, "isMainWorktree": i == 0, "parentWorktreeId": parent.get(p),
			"botOwner": owners.get(p)} for i, p in enumerate(paths)]

	def agents(self, path: str) -> list[dict] | None:
		"""The agents of an existing folder, from `agent_states`."""
		self.events.append(("agents", path))
		return [{"state": s} for s in self.agent_states.get(path, [])] if Path(path).is_dir() else None

	def remove_worktree(self, selector: str) -> str:
		"""Removes the git worktree at `path:<path>` as Orca does; `fail_rm` is Orca's refusal instead."""
		self.events.append(("rm_worktree", selector))
		if self.fail_rm:
			return self.fail_rm
		path = selector.partition(":")[2]
		common = subprocess.run(["git", "-C", path, "rev-parse", "--path-format=absolute", "--git-common-dir"],
			capture_output=True, text=True).stdout.strip()
		main = Path(common).parent  # run git from the main checkout: Windows cannot delete the folder git runs in
		p = subprocess.run(["git", "-C", str(main), "worktree", "remove", "--force", path], capture_output=True, text=True)
		if p.returncode != 0:
			return p.stderr.strip()
		self.removed_worktrees.append(path)
		return ""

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
