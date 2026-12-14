"""stage issue|pr <id> <stage> [reason]: move an item or a change to a stage by hand or from an agent. The reason is
commented on it and goes in the run log; a move to needs-human also raises the owner's desktop alert with it."""
from __future__ import annotations

from . import notify, runlog
from .context import Context
from .errors import Die, Usage
from .ports import Forge, Refused, Tracker


def run(ctx: Context, tracker: Tracker, forge: Forge, args: list[str]) -> int:
	if not 3 <= len(args) <= 4 or args[0] not in ("issue", "pr"):
		raise Usage("stage issue|pr <id> <stage> [reason]")
	kind, id, stage = args[:3]
	why = args[3] if len(args) > 3 else ""
	target = tracker if kind == "issue" else forge
	try:
		target.set_stage(id, stage)
		if why:
			target.comment(id, f"→ **{stage}**: {why}")
	except (ValueError, Refused) as e:
		raise Die(f"could not move {kind} {id} to {stage}: {e}") from e
	runlog.append(ctx, "stage", f"{kind}#{id}", stage, "0", why)
	if stage == "needs-human":
		notify.needs_human(id, why)
	return 0
