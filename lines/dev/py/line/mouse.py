"""mouse claim|release|status [pr]: the real mouse for QA. Each time the owner agrees (the flag `qa:mouse-ok`), only one run may use it.

  mouse claim <pr>    exit 0: this run holds the mouse and took the flag; exit 1: no mouse for this run, or it already holds it.
                      `BACKGROUND=again`: the PR has a new commit since QA's `needs-mouse`, so check the background part again.
  mouse release <pr>  give the mouse back when done (even if the run fails midway). `verdict ... qa` releases it too.
                      A bot run can release only its own lock; from the main checkout (not a linked worktree) the owner can release any.
  mouse status        the PR the mouse is held for, the run holding it, and since when.

The lock is a folder in the state folder: `os.mkdir` is atomic on every system, so of two overlapping runs only one makes
it. The run with the lock takes the flag with `Forge.take_flag`, which is True only for the caller that removed it; that run
alone gets the mouse, so one approval cannot be reused. The lock names that run (`Context.run_name`), and only that run counts
as the holder. The lock never expires by itself: a QA run can be long, and there is no sure way to know it has stopped. The
run holding it releases it: by hand, with its verdict on the PR, or when it is told to stop because the PR left QA's hands.
For a run that has stopped, the owner does (`release <pr>` from the main checkout).
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from factory import host, runlog
from factory.context import Context
from factory.errors import Die, Usage
from factory.ports import Change, ChangeId, Forge, Refused, Tracker, Unverified, verdicts_in

FLAG = "qa:mouse-ok"


def waits_for_mouse(c: Change) -> bool:
	"""At `needs-human` with the `qa:needs-mouse` mark QA itself wrote: the PR waits for a mouse loan. The one definition of that state."""
	return "needs-human" in c.stages and "qa:needs-mouse" in c.flags


def mouse_ready(c: Change) -> bool:
	"""The owner lent QA the real mouse (`qa:mouse-ok`) and the PR is at `qa`, or waits for the mouse (`waits_for_mouse`).
	Anywhere else the label has no effect. `mouse claim` applies the same rule."""
	return "qa:mouse-ok" in c.flags and ("qa" in c.stages or waits_for_mouse(c))


def lock_dir(ctx: Context) -> Path:
	return ctx.state_dir / "mouse.lock"


@dataclass(frozen=True)
class Holder:
	"""Who has the mouse, as the lock's `owner` file says: `pr#<n> <time> <run>`."""
	pr: str = "unknown"  # when the file is missing (a holder that died between mkdir and the write)
	since: str = "unknown"
	run: str = ""        # "" in a lock that names no run (written before #132)

	def __str__(self) -> str:
		return f"pr#{self.pr} by {self.run or 'an unnamed run'} since {self.since}"


def holder(ctx: Context) -> Holder | None:
	"""Who has the mouse; None when it is free."""
	lock = lock_dir(ctx)
	if not lock.is_dir():
		return None
	try:
		pr, since, run, *_ = [*(lock / "owner").read_text(encoding="utf-8").split(), "", "", ""]
	except OSError:
		return Holder()
	return Holder(pr.removeprefix("pr#") or "unknown", since or "unknown", run)


def holds(ctx: Context, pr: str) -> bool:
	"""This run is the one holding the mouse for this PR. A lock that names no run is nobody's here."""
	held = holder(ctx)
	return held is not None and held.pr == pr and held.run != "" and held.run == ctx.run_name


def status(ctx: Context) -> str:
	held = holder(ctx)
	return f"held: {held}" if held else "free"


def claim(ctx: Context, forge: Forge, pr: str) -> None:
	"""Take the mouse for this PR, or raise Die. A failure at any step leaves no lock behind and the flag where it was."""
	if not ctx.run_name:
		raise Die("only a bot run can claim the mouse, since the lock names the run: use the factory/bin/factory of the run's own "
			"workspace (bot-<station>-<time>)")
	lock = lock_dir(ctx)
	try:
		os.mkdir(lock)
	except FileExistsError:
		if holds(ctx, pr):
			first = "do the background part again (BACKGROUND=again), then " if background_again(forge, pr) else ""
			raise Die(f"this run already holds the mouse for PR #{pr}: {first}go on with the mouse scenarios and give the verdict") from None
		held = holder(ctx) or Holder()
		raise Die(f"the mouse is taken ({held}). PR #{pr} at qa: do the background part only. At needs-human: end this run "
			"without a verdict. If the run holding it has fully stopped, the owner releases the lock from the main checkout with: "
			f"factory mouse release pr#{held.pr}") from None
	try:
		(lock / "owner").write_text(f"pr#{pr} {datetime.now(timezone.utc):%Y-%m-%dT%H:%M:%SZ} {ctx.run_name}\n", encoding="utf-8", newline="\n")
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


def background_again(forge: Forge, pr: str) -> bool:
	"""The PR waits for the mouse with another HEAD than the one QA's last `needs-mouse` covers, or that can't be read."""
	try:
		change = forge.get(ChangeId(pr))
		covered = [v.sha for v in verdicts_in(forge.comments(ChangeId(pr))) if (v.station, v.result) == ("qa", "needs-mouse")]
	except Unverified:
		return True
	return waits_for_mouse(change) and covered[-1:] != [change.head_sha]


def release(ctx: Context, pr: str) -> None:
	"""Give the mouse back. Nothing to do when it is free; Die when it is held for another PR or, outside the main checkout,
	by another run."""
	pr = pr.removeprefix("pr#")
	held = holder(ctx)
	if held is None:
		return
	if held.pr != pr:
		raise Die(f"the mouse lock belongs to {held}, not PR #{pr}")
	mine = held.run != "" and held.run == ctx.run_name
	if not mine and not ctx.in_main_checkout:
		raise Die(f"the mouse lock belongs to {held}, not this run. If that run has fully stopped, the owner releases it from the main checkout")
	host.remove_tree(lock_dir(ctx))
	runlog.append(ctx, "qa-mouse", f"pr#{pr}", "released")


def give_back(ctx: Context, pr: str) -> None:
	"""Release the mouse if this run holds it for this PR. A failed release is logged and does not stop the caller."""
	try:
		if holds(ctx, pr):
			release(ctx, pr)
	except Die:  # the lock changed hands in between: nothing of this run's is left to give back
		pass
	except OSError as e:
		ctx.log_error(f"mouse: could not release the lock for PR #{pr}: {e}")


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
	if background_again(forge, pr):
		print("BACKGROUND=again")
	return 0
