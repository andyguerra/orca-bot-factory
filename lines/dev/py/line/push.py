"""push: scan the commits of the checked-out branch for secrets and push them, for work that is not ready for the gate (RUN.md
step 5) or needs no new gate (the Medic's merge). The scan and the push are the gate's own (gate.scan_and_push); this command
runs no verify.sh, writes no status and logs no pass (GHSA-3prw-mgmj-c3h5).
"""
from __future__ import annotations

from pathlib import Path

from factory import host
from factory.context import Context
from factory.errors import Die, Usage

from . import gate, worktree


def push(ctx: Context, repo: Path) -> int:
	"""Exit code: 0 when the branch is on origin or has nothing to push, 1 when the scan stopped it (the gate's refusal is printed)."""
	base, branch = worktree.base(ctx), worktree.branch(repo)
	if branch in ("", "HEAD", base):
		raise Die(f"not on a work branch ({branch or 'no commit'}): nothing pushed")
	# New files count, unlike in the gate: `factory cleanup` keeps a workspace that has one.
	if gate.uncommitted(repo, "normal"):
		raise Die("uncommitted changes: nothing pushed")
	if host.git(repo, "merge-base", "--is-ancestor", "HEAD", f"origin/{base}").returncode == 0:
		print(f"nothing to push: {branch} has no commits of its own")
		return 0
	sha = worktree.head(repo)
	if not gate.scan_and_push(ctx, repo, base, branch, sha):
		return 1
	print(f"PUSHED {sha[:12]} to origin/{branch}")
	return 0


def run(ctx: Context, args: list[str]) -> int:
	if args:
		raise Usage("push")
	return push(ctx, worktree.top())
