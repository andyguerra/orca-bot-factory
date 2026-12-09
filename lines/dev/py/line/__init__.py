"""The dev line's commands, `factory <command>`: what its stations and prechecks ask of the tracker and the forge.

`factory.cli` looks a command up here when the engine does not have it. Each command's `run` takes the tracker and the
forge as arguments, so tests hand it fakes; this module loads the real ones.
"""
from __future__ import annotations

from factory import context, trackers
from factory.cli import FACTORY_DIR
from factory.errors import Die
from factory.ports import Refused, Unverified

from . import claim, escalate, gate, has_work, mouse, next_pr, open_pr, still_mine, verdict

USAGE = """dev line:
  claim <lane>                                      take work for builder lane opus|sonnet: prints MODE, ISSUE, PR and BRANCH lines
  has-work <lane>                                   exit 0 when the lane has work to claim (the builder's precheck)
  next-pr <stage> [S|M]                             print the oldest open PR at the stage (size S, or not S); exit 1 when none
  still-mine <pr> <stage> <station>                 exit 0 while the PR is at the stage; 1 once it left (logged stale); 2 when unreadable
  gate                                              scan for secrets, push, run tools/dev/verify.sh, write the factory/checks status
  open-pr <item>                                    open the PR for this branch (the gate must be green on HEAD); prints PR=<id>
  verdict <pr> <station> <verdict> [report.md]      a station's verdict: pass|changes|needs-human|noship (QA also needs-mouse)
  escalate <item> "<reason>" [pr]                   hand builder:sonnet's work to builder:opus
  mouse claim|release|status [pr]                   the exclusive real mouse for QA"""


def _command(module):
	def command(args: list[str]) -> int:
		ctx = context.load(FACTORY_DIR)
		tracker, forge = trackers.load(ctx)
		try:
			return module.run(ctx, tracker, forge, args)
		except (Unverified, Refused) as e:  # a read or write the tracker or the forge did not complete: a refusal, not a crash
			raise Die(str(e)) from e
	return command


COMMANDS = {"claim": _command(claim), "escalate": _command(escalate), "gate": _command(gate), "has-work": _command(has_work),
	"mouse": _command(mouse), "next-pr": _command(next_pr), "open-pr": _command(open_pr), "still-mine": _command(still_mine),
	"verdict": _command(verdict)}
