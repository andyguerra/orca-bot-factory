"""propose <title> <body-file>: the one way the Improver, the codebase health check and the Medic file an issue (#51).

The issue is always created at `idea`, with no builder or size flag: a bot changing the factory's own rules waits for a
person, who approves it by moving it to `ready` and adding those flags. The gate is this command, not a sentence in a
role file that an agent can forget."""
from __future__ import annotations

from pathlib import Path

from factory import runlog
from factory.context import Context
from factory.errors import Die, Usage
from factory.ports import Forge, Tracker

from . import needs

IDEA = "factory:idea"  # the only label: never another stage, no builder or size flag


def run(ctx: Context, tracker: Tracker, forge: Forge, args: list[str]) -> int:
	if len(args) != 2 or not args[0].strip() or not args[1]:
		raise Usage("propose <title> <body-file>")
	try:
		body = Path(args[1]).read_text(encoding="utf-8")
	except OSError as e:
		raise Die(f"cannot read {args[1]}: {e}") from e
	needs.require(body, "the proposal body")
	item = tracker.create(args[0].strip(), body, [IDEA])
	runlog.append(ctx, "propose", f"issue#{item}", "proposed")
	print(f"ISSUE={item}")
	return 0
