"""A builder's checkout for the tests of the commands that run git (gate, open-pr, escalate): the Rig's temp repo with a bare
`origin` to push to, a feature branch to commit on, and the project's tools/dev/verify.sh."""
from __future__ import annotations

import dataclasses
import os
from pathlib import Path
from unittest import mock

from factory import lease
from factory.context import Context
from fakegithub import Rig


def as_run(ctx: Context, name: str = "bot-qa-20260101T000000") -> Context:
	"""`ctx` as a bot run in the workspace `name` sees it: its own checkout, the state folder every run shares."""
	return dataclasses.replace(ctx, repo_root=ctx.repo_root.parent / name)


def in_chat(session: str):
	"""Commands run in Orca chat `session`; "" is a terminal, outside any chat. The tests may themselves run in a chat."""
	return mock.patch.dict(os.environ, {lease.SESSION_ENV: session})


class BuilderRig(Rig):
	def __init__(self, verify: str | None = "exit 0"):
		super().__init__()
		self.root = self.repo.root
		self.remote = self.repo.tmp / "remote.git"
		if verify is not None:
			self.write("tools/dev/verify.sh", f"#!/bin/sh\n{verify}\n")
		self.repo.publish()

	def write(self, path: str, text: str | bytes) -> None:
		p = self.root / path
		p.parent.mkdir(parents=True, exist_ok=True)
		p.write_bytes(text if isinstance(text, bytes) else text.encode("utf-8"))

	def git(self, *args: str) -> str:
		return self.repo.git(*args)

	def quietly(self, *args: str) -> None:
		try:
			self.repo.git(*args)
		except AssertionError:
			pass

	def fresh_branch(self, name: str, pushed: bool = False) -> None:
		"""Check out `name` as a new branch of main, whatever an earlier test left of it here (and on origin when `pushed`)."""
		if pushed:
			self.quietly("push", "-q", "origin", "--delete", name)
		self.git("checkout", "-q", "-f", "-B", name, "main")

	def commit(self, path: str = "work.txt", text: str | bytes = "work\n", message: str = "work") -> str:
		"""Commit a file on the current branch; returns the new HEAD."""
		self.write(path, text)
		self.git("add", "-A")
		self.git("commit", "-q", "-m", message)
		return self.git("rev-parse", "HEAD").strip()

	def add_submodule(self, branch: str) -> Path:
		"""Commit a submodule on the current branch, then a commit in it that only its own `branch` here has. Returns its origin."""
		origin = self.repo.tmp / "sub.git"
		self.git("clone", "-q", "--bare", self.remote.as_posix(), str(origin))
		self.git("-c", "protocol.file.allow=always", "submodule", "add", "-q", origin.as_posix(), "sub")
		self.repo.git("checkout", "-q", "-B", branch, "origin/main", cwd=self.root / "sub")
		self.repo.git("commit", "-q", "--allow-empty", "-m", "in the submodule", cwd=self.root / "sub")
		self.commit("with-sub.txt", "sub\n", "submodule")
		return origin

	def remote_has(self, branch: str) -> bool:
		try:
			self.repo.git("--git-dir", self.remote.as_posix(), "rev-parse", "-q", "--verify", f"refs/heads/{branch}")
		except AssertionError:  # rev-parse exits 1 for a ref that is not there
			return False
		return True
