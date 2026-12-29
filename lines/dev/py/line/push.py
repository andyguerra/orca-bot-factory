"""push: scan the commits of the checked-out branch for secrets and push them, for unfinished work (RUN.md step 5). The scan and
the push are the gate's own (gate.scan_and_push); this command runs no verify.sh, writes no status and logs no pass
(GHSA-3prw-mgmj-c3h5).
"""
from __future__ import annotations

from pathlib import Path

from factory import cleanup, host
from factory.context import Context
from factory.errors import Die, Usage

from . import gate, worktree


@gate._stored_history()
def push(ctx: Context, repo: Path) -> int:
	"""Exit code: 0 when the branch is pushed or has nothing to push, 1 when the scan stopped it (the gate's refusal is printed)."""
	if cleanup.on_a_remote(repo):
		left = "; the changes that are not committed stay in this workspace" if host.git(repo, "status", "--porcelain").stdout.strip() else ""
		print(f"nothing to push: {worktree.head(repo)[:12]} is already on a remote branch{left}")
		return 0
	base, branch = worktree.base(ctx), worktree.branch(repo)
	if branch in ("", "HEAD", base):
		raise Die(f"not on a work branch ({branch or 'no commit'}): nothing pushed")
	if gate.uncommitted(repo):
		raise Die("uncommitted changes: nothing pushed")
	sha = worktree.head(repo)
	if not gate.scan_and_push(ctx, repo, base, branch, sha, station="push"):
		return 1
	print(f"PUSHED {sha[:12]} to origin/{branch}")
	return 0


def run(ctx: Context, args: list[str]) -> int:
	if args:
		raise Usage("push")
	return push(ctx, worktree.top())
