"""mouse claim|release|status [pr]: the real mouse for QA. Each time the owner agrees (the flag `qa:mouse-ok`), only one run may use it.

  mouse claim <pr>    exit 0: this run holds the mouse and took the flag; exit 1: no mouse for this run.
  mouse release <pr>  give the mouse back when done (even if the run fails midway). `verdict ... qa` releases it too.
  mouse status        who holds the mouse, and since when.

The lock is a folder in the state folder: `os.mkdir` is atomic on every system, so of two overlapping runs only one makes
it. The run with the lock takes the flag with `Forge.take_flag`, which is True only for the caller that removed it; that run
alone gets the mouse, so one approval cannot be reused. The lock never expires by itself: a QA run can be long, and there is
no sure way to know it has stopped. It is released by the run holding it, when QA gives that PR a verdict, or by the owner
by hand (`release <pr>`).
"""
from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path

from factory import host, runlog
from factory.context import Context
from factory.errors import Die, Usage
from factory.ports import ChangeId, Forge, Refused, Tracker, Unverified

from .next_pr import mouse_ready

FLAG = "qa:mouse-ok"


def lock_dir(ctx: Context) -> Path:
	return ctx.state_dir / "mouse.lock"


def _owner(lock: Path) -> str:
	"""`pr#<n> <time>` as the holder wrote it; "" when the file is missing (a holder that died between mkdir and the write)."""
	try:
		return (lock / "owner").read_text(encoding="utf-8").strip()
	except OSError:
		return ""


def holds(ctx: Context, pr: str) -> bool:
	"""This PR is the one the mouse lock is held for."""
	return _owner(lock_dir(ctx)).split()[:1] == [f"pr#{pr}"]


def status(ctx: Context) -> str:
	lock = lock_dir(ctx)
	return f"held: {_owner(lock) or '?'}" if lock.is_dir() else "free"


def claim(ctx: Context, forge: Forge, pr: str) -> None:
	"""Take the mouse for this PR, or raise Die. A failure at any step leaves no lock behind and the flag where it was."""
	lock = lock_dir(ctx)
	try:
		os.mkdir(lock)
	except FileExistsError:
		owner = _owner(lock) or "?"
		raise Die(f"another run holds the mouse ({owner}); this run does the background part only. If that run has fully "
			f"stopped, release the lock with: factory mouse release {owner.split()[0]}") from None
	try:
		(lock / "owner").write_text(f"pr#{pr} {datetime.now(timezone.utc):%Y-%m-%dT%H:%M:%SZ}\n", encoding="utf-8", newline="\n")
		try:
			change = forge.get(ChangeId(pr))
			lent = change.state == "open" and mouse_ready(change)
		except Unverified:
			lent = False
		if not lent:
			raise Die(f"PR #{pr} has no mouse loan (no {FLAG}, another run already used the flag, or the PR has not passed review)")
		try:
			took = forge.take_flag(ChangeId(pr), FLAG)  # one DELETE: it fails when the flag is gone, and so does an API error
		except Refused:
			took = False
		if not took:
			raise Die(f"could not confirm removing {FLAG} on PR #{pr} (flag withdrawn or API error); this run will not use the mouse")
	except BaseException:
		host.remove_tree(lock)
		raise
	runlog.append(ctx, "qa-mouse", f"pr#{pr}", "claimed")


def release(ctx: Context, pr: str) -> None:
	"""Give the mouse back. Nothing to do when it is free; Die when it is held for another PR."""
	pr = pr.removeprefix("pr#")
	lock = lock_dir(ctx)
	if not lock.is_dir():
		return
	owner = _owner(lock)
	if owner.split()[:1] != [f"pr#{pr}"]:
		raise Die(f"the mouse lock belongs to {owner or '?'}, not PR #{pr}")
	host.remove_tree(lock)
	runlog.append(ctx, "qa-mouse", f"pr#{pr}", "released")


def run(ctx: Context, tracker: Tracker, forge: Forge, args: list[str]) -> int:
	if not 1 <= len(args) <= 2:
		raise Usage("mouse claim|release|status [pr]")
	cmd, pr = args[0], args[1] if len(args) > 1 else ""
	if cmd == "status":
		print(status(ctx))
		return 0
	if cmd not in ("claim", "release"):
		raise Die(f"invalid command: {cmd}")
	if not pr:
		raise Die("missing PR number")
	if cmd == "release":
		release(ctx, pr)
		return 0
	claim(ctx, forge, pr)
	print(f"MOUSE=pr#{pr}")
	return 0
