"""Where a command runs: the installed factory/ folder, the repository around it, its settings and the shared state folder."""
from __future__ import annotations

import subprocess
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from . import host
from .config import Config


@dataclass(frozen=True)
class Context:
	factory_dir: Path  # <repo>/factory, the copy this command was started from
	repo_root: Path    # the checkout or worktree holding that factory/
	state_dir: Path    # <git common dir>/factory: shared by every worktree, never committed
	cfg: Config

	@property
	def run_name(self) -> str:
		"""The bot run this command belongs to: its workspace's name (bot-<station>-<time>); "" outside a run's workspace."""
		from .workspace import station_of  # here, not at the top: workspace.py imports this module
		name = self.repo_root.name
		return name if station_of(name) else ""

	@property
	def in_main_checkout(self) -> bool:
		"""This is the repository's main checkout, not a linked worktree, whatever its folder is called. False when git can't say."""
		r = subprocess.run(["git", "-C", str(self.repo_root), "rev-parse", "--path-format=absolute", "--git-dir", "--git-common-dir"],
			capture_output=True, text=True)
		dirs = r.stdout.splitlines()
		return r.returncode == 0 and len(dirs) == 2 and dirs[0] == dirs[1]

	@property
	def runs(self) -> Path:
		return self.state_dir / "runs.jsonl"

	@property
	def logs(self) -> Path:
		return self.state_dir / "logs"

	def log_error(self, message: str) -> None:
		"""Append a timestamped line to errors.log, where the Medic looks. Best effort: a full disk must not stop the run."""
		try:
			host.append_line(self.logs / "errors.log", f"{datetime.now(timezone.utc):%Y-%m-%dT%H:%M:%SZ} {message}\n")
		except OSError:
			pass


def load(factory_dir: Path) -> Context:
	factory_dir = factory_dir.resolve()
	repo_root = factory_dir.parent
	common = subprocess.run(["git", "-C", str(repo_root), "rev-parse", "--path-format=absolute", "--git-common-dir"],
		capture_output=True, text=True, check=True).stdout.strip()
	state_dir = Path(common) / "factory"
	(state_dir / "logs").mkdir(parents=True, exist_ok=True)
	return Context(factory_dir, repo_root, state_dir, Config.load(factory_dir))
