"""The git checkout a builder command works in: the worktree around the current folder (not the factory/ copy the command
was started from, though that is usually inside it), its branch and its HEAD."""
from __future__ import annotations

import subprocess
from pathlib import Path

from factory import host
from factory.context import Context
from factory.errors import Die


def top() -> Path:
	"""The root of the checkout the command was run in."""
	r = subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True, encoding="utf-8", errors="replace",
		check=False)
	if r.returncode != 0:
		raise Die("run this from inside the build worktree (not a git checkout)")
	return Path(r.stdout.strip())


def base(ctx: Context) -> str:
	"""The branch changes are made against (FACTORY_BASE)."""
	name = ctx.cfg.get("FACTORY_BASE")
	if not name:
		raise Die("FACTORY_BASE in factory/config.sh is empty")
	return name


def branch(repo: Path) -> str:
	"""The checked-out branch, or "" when it cannot be read (no commit yet, not a checkout)."""
	r = host.git(repo, "rev-parse", "--abbrev-ref", "HEAD")
	return r.stdout.strip() if r.returncode == 0 else ""


def head(repo: Path) -> str:
	"""The full SHA of HEAD."""
	r = host.git(repo, "rev-parse", "HEAD")
	if r.returncode != 0:
		raise Die(f"could not read HEAD in {repo}: {(r.stderr or r.stdout).strip()}")
	return r.stdout.strip()
