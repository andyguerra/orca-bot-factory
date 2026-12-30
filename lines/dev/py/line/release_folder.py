"""release-folder add|remove: the folder `release.sh` checks a release commit out in. It is beside the checkout, not inside .git/,
where Jest finds no tests (#364)."""
from __future__ import annotations

import os
from pathlib import Path

from factory import host
from factory.context import Context
from factory.errors import Die, Usage

from . import combination


def place(ctx: Context) -> Path:
	return combination.folders_dir(ctx).with_name("factory-release")


def add(ctx: Context, commit: str) -> Path:
	"""The folder with `commit` checked out, after removing what a failed release left there or in the place used before #364."""
	folder = place(ctx)
	remove(ctx, folder)
	_delete(ctx, ctx.state_dir / "release-wt")
	try:
		folder.parent.mkdir(parents=True, exist_ok=True)
	except OSError as e:
		raise Die(f"could not make {folder.parent.as_posix()}: {e}") from e
	made = host.git(ctx.repo_root, "worktree", "add", "-q", "--detach", str(folder), commit)
	if made.returncode != 0:
		raise Die(f"git could not check out {commit[:12]} in {folder.as_posix()}: {made.stderr.strip()}")
	return folder


def remove(ctx: Context, folder: Path) -> None:
	if os.path.lexists(folder) and not _ours(ctx, folder):
		raise Die(f"{folder.as_posix()} is not a worktree of this repository, so it stays: move it away, a release needs that place")
	_delete(ctx, folder)


def _ours(ctx: Context, folder: Path) -> bool:
	"""Whether it is a worktree of this repository, or an empty folder: what `_delete` leaves when a process still sits in it."""
	if host.is_link(folder) or not folder.is_dir():
		return False
	if not any(folder.iterdir()):
		return True
	r = host.git(folder, "rev-parse", "--path-format=absolute", "--show-toplevel", "--git-common-dir")
	if r.returncode != 0:
		return False
	top, common = r.stdout.splitlines()
	return os.path.samefile(top, folder) and os.path.samefile(common, ctx.state_dir.parent)


def _delete(ctx: Context, folder: Path) -> None:
	"""The .git file goes last: when a process holds another file, the next run still sees whose folder it is. `git worktree
	remove` alone forgets the worktree also when it could not delete all of it."""
	try:
		if folder.is_dir():
			for entry in list(_any_length(folder).iterdir()):
				if entry.name != ".git":
					host.remove_tree(entry)
		# Twice --force: a run killed during `worktree add` leaves the worktree locked.
		host.git(ctx.repo_root, "worktree", "remove", "--force", "--force", str(folder))
		host.remove_tree(folder)
		host.git(ctx.repo_root, "worktree", "prune")
	except OSError as e:
		raise Die(f"could not remove {folder.as_posix()}: {e}") from e


def _any_length(folder: Path) -> Path:
	"""Windows refuses paths over 260 characters without this prefix, and a node_modules has them."""
	return Path(f"\\\\?\\{folder}") if host.WINDOWS and folder.drive.endswith(":") else folder


def run(ctx: Context, args: list[str]) -> int:
	if len(args) == 2 and args[0] == "add":
		print(add(ctx, args[1]).as_posix())
	elif args == ["remove"]:
		remove(ctx, place(ctx))
	else:
		raise Usage("release-folder add <commit> | release-folder remove")
	return 0
