"""Shared helpers for the factory's Python tests: a throwaway git repo holding a copy of the installed factory/."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest import mock

import windows_exe
from factory import context, host
from factory.cli import FACTORY_DIR
from factory.config import Catalog, Config, Settings


def config(**values: str) -> Config:
	return Config(values, Catalog.read(FACTORY_DIR / "defaults" / "config.sh"))


def link_dir(target: Path, link: Path) -> None:
	"""Make `link` point at the folder `target`: a symlink, or on Windows a junction, which needs no admin rights
	or Developer Mode. Removing the link never removes what it points at."""
	if not host.WINDOWS:
		os.symlink(target, link)
		return
	import _winapi
	_winapi.CreateJunction(str(target), str(link))


class TempRepo:
	"""A temp git repo with factory/ copied in. Use as a context manager; the folder is removed afterwards."""

	def __init__(self, name: str = "repo"):
		self._tmp = tempfile.TemporaryDirectory()
		self.tmp = Path(self._tmp.name).resolve()
		self.root = self.tmp / name
		self.home = self.tmp / "home"
		self._env = mock.patch.dict(os.environ, {"FACTORY_HOME": str(self.home)})
		self._env.start()
		self.wt = self.tmp / f"{name}-wt"  # where the run worktrees of this repo live
		self.root.mkdir()
		subprocess.run(["git", "init", "-q", "-b", "main", str(self.root)], check=True)
		# A main branch without the factory, as before an install is committed: the settings are then the main checkout's own.
		subprocess.run(["git", "-C", str(self.root), "fast-import", "--quiet"], check=True,
			input=b"commit refs/remotes/origin/main\ncommitter t <t@t> 0 +0000\ndata 0\n\n")
		# On Windows each file costs about 4 ms to write and delete, so leave out what most tests never read: tests/, changelog/
		# and py/, which install_code adds for a test that starts the launcher (#60).
		# Leave out project.env too: it holds the owner's board and digest issue, which no test may see (#146).
		shutil.copytree(FACTORY_DIR, self.root / "factory", ignore=shutil.ignore_patterns("py", "tests", "changelog", "project.env"))
		self.factory = self.root / "factory"
		# Start from the line's shipped settings, never the owner's edited config.sh and stations.tsv (#9).
		for name in ("config.sh", "stations.tsv"):
			shipped = FACTORY_DIR / "tests" / f"shipped-{name}"
			if shipped.is_file():
				shutil.copyfile(shipped, self.factory / name)
		self.append_config('FACTORY_REPO="acme/app"\nFACTORY_OWNER="acme"\nFACTORY_BASE="main"\n'
			f'FACTORY_MAIN_CHECKOUT="{self.root.as_posix()}"\n')
		# Until install_code, the launcher runs this stub, and close() fails the test: one that expects a failure would pass
		# without it. The marker's path is absolute because a worktree of this repo gets a copy of the stub.
		self._stub_ran = self.tmp / "launcher-stub-ran"
		(self.factory / "py").mkdir()
		(self.factory / "py" / "run.py").write_text(f"open({str(self._stub_ran)!r}, 'w').close()\nraise SystemExit(2)\n", encoding="utf-8")

	def install_code(self) -> None:
		"""Put the engine's factory/py in place of the stub, for a test that starts this copy's launcher."""
		if not (self.factory / "py" / "factory").is_dir():
			shutil.copytree(FACTORY_DIR / "py", self.factory / "py", ignore=shutil.ignore_patterns("__pycache__"), dirs_exist_ok=True)

	def append_config(self, text: str) -> None:
		with open(self.factory / "config.sh", "a", encoding="utf-8", newline="\n") as f:
			f.write(text)

	def append_pc(self, text: str) -> None:
		"""The owner's own settings for this repo, which count at once: a line of factory/config.sh counts once it is on origin."""
		entry = self.home / "projects" / "repo"
		if not entry.is_dir():
			self.add_entry()
		with open(entry / "config.sh", "a", encoding="utf-8", newline="\n") as f:
			f.write(text)

	def add_entry(self, name: str = "repo", path: Path | None = None, config: str = "", stations: str | None = None) -> Path:
		entry = self.home / "projects" / name
		entry.mkdir(parents=True)
		(entry / "path").write_text(f"{(path or self.root).as_posix()}\n", encoding="utf-8", newline="\n")
		(entry / "config.sh").write_text(config, encoding="utf-8", newline="\n")
		if stations is not None:
			(entry / "stations.tsv").write_text(stations, encoding="utf-8", newline="\n")
		return entry

	def settings(self) -> Settings:
		return context.read_settings(context.place(self.factory))

	def ctx(self) -> context.Context:
		return context.load(self.factory)

	def git(self, *args: str, cwd: Path | None = None) -> str:
		"""Run git in `cwd` (default: the repo) as a throwaway author; returns its stdout, raises on failure."""
		r = subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "-C", str(cwd or self.root), *args],
			capture_output=True, text=True, encoding="utf-8", errors="replace")
		if r.returncode != 0:
			raise AssertionError(f"git {' '.join(args)}: {r.stderr}")
		return r.stdout

	def publish(self, base: str = "main") -> None:
		"""Commit everything and push it to a bare `origin`, like a project whose factory/ is on its base branch. Points
		FACTORY_MAIN_CHECKOUT and FACTORY_BASE at it, so `factory start` runs against this repo."""
		remote = self.tmp / "remote.git"
		subprocess.run(["git", "init", "-q", "--bare", "-b", base, str(remote)], check=True)
		self.git("remote", "add", "origin", remote.as_posix())
		self.git("add", "-A")
		self.git("commit", "-qm", "base")
		self.git("push", "-q", "origin", base)
		self.append_config(f'FACTORY_MAIN_CHECKOUT="{self.root.as_posix()}"\nFACTORY_BASE="{base}"\n')

	def exclude(self, pattern: str) -> None:
		"""Ignore `pattern` in every worktree, like the project's .gitignore line for its build folder."""
		with open(self.root / ".git" / "info" / "exclude", "a", encoding="utf-8", newline="\n") as f:
			f.write(pattern + "\n")

	def fake_orca_env(self, env: dict | None = None) -> dict:
		"""`env` (default: this process's) with ORCA set to fake_orca.py, so the launcher never reaches the owner's Orca."""
		script = Path(__file__).with_name("fake_orca.py")
		# In its own folder: a file named `orca` beside the fake's `orca/workspaces/` would block that folder (POSIX).
		(self.tmp / "bin").mkdir(exist_ok=True)
		if host.WINDOWS:
			wrapper = self.tmp / "bin" / "Scripts" / "orca.exe"
			if not wrapper.is_file():
				windows_exe.make(self.tmp / "bin", "orca", [sys.executable, str(script)])
		else:
			wrapper = self.tmp / "bin" / "orca"
			wrapper.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n', encoding="utf-8")
			wrapper.chmod(0o755)
		return {**(os.environ if env is None else env), "ORCA": str(wrapper)}

	def run_factory(self, *args: str, cwd: Path | None = None, env: dict | None = None) -> subprocess.CompletedProcess:
		"""Run this copy's launcher, as a bot does from bash, cmd.exe or PowerShell; stdout and stderr stay apart, as bytes.
		Its `orca` is always the fake (fake_orca_env)."""
		self.install_code()
		launcher = self.factory / "bin" / ("factory.cmd" if host.WINDOWS else "factory")
		return subprocess.run([str(launcher), *args], cwd=cwd, env=self.fake_orca_env(env), capture_output=True)

	def close(self) -> None:
		self._env.stop()
		stub_ran = self._stub_ran.exists()
		self._tmp.cleanup()
		if stub_ran:
			raise AssertionError("a test started this copy's launcher without TempRepo.install_code()")

	def __enter__(self) -> "TempRepo":
		return self

	def __exit__(self, *exc) -> None:
		self.close()
