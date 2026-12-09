"""The dev line's commands, `factory <command>`: what its stations and prechecks ask of the tracker and the forge.

`factory.cli` looks a command up here when the engine does not have it. Each command's `run` takes the tracker and the
forge as arguments, so tests hand it fakes; this module loads the real ones.
"""
from __future__ import annotations

from factory import context, trackers
from factory.cli import FACTORY_DIR

from . import claim, has_work, next_pr, still_mine

USAGE = """dev line:
  claim <lane>                                      take work for builder lane opus|sonnet: prints MODE, ISSUE, PR and BRANCH lines
  has-work <lane>                                   exit 0 when the lane has work to claim (the builder's precheck)
  next-pr <stage> [S|M]                             print the oldest open PR at the stage (size S, or not S); exit 1 when none
  still-mine <pr> <stage> <station>                 exit 0 while the PR is at the stage; 1 once it left (logged stale); 2 when unreadable"""


def _command(module):
	def command(args: list[str]) -> int:
		ctx = context.load(FACTORY_DIR)
		tracker, forge = trackers.load(ctx)
		return module.run(ctx, tracker, forge, args)
	return command


COMMANDS = {"claim": _command(claim), "has-work": _command(has_work), "next-pr": _command(next_pr),
	"still-mine": _command(still_mine)}
