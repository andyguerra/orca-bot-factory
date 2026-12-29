"""What a run's Orca workspace shows (#68): `<Bot> · #<n> <short title>`, links to the issue and the PR, and the board status
of the stage the work is at. `factory start` already wrote the station and the chat's session id into its comment.

Only a run's own workspace (the folder `factory start` made) is labelled: the same command run as a precheck or by a person
in the main checkout changes nothing. Whatever fails here is a warning in the run log, never a failed command.
"""
from __future__ import annotations

import contextlib
import sys

from factory import runlog, stations
from factory.context import Context
from factory.orca import Orca
from factory.ports import Change, ChangeId, Forge, Item, ItemId, Tracker

# Board status (DEFAULT_WORKSPACE_STATUSES in src/shared/workspace/status/workspace-status-defaults.ts in
# github.com/stablyai/orca) for each stage a run labels its work at: claim (building), open-pr and a reviewer's pick
# (review), QA's pick (qa).
STATUS = {
	"building": "in-progress",
	"review": "in-review",
	"qa": "in-review",
}

_TITLE_MAX = 40


def _bot(ctx: Context, station: str) -> str:
	"""The bot that runs `station` (stations.tsv's first row with that section), or the station itself."""
	try:
		return next((s.bot for s in stations.load(ctx.factory_dir / "stations.tsv") if s.section == station), station)
	except (OSError, ValueError):
		return station


def _name(bot: str, ref: str, title: str) -> str:
	short = " ".join(title.split())
	if len(short) > _TITLE_MAX:
		short = short[:_TITLE_MAX - 1].rstrip() + "…"
	return f"{bot} · {ref} {short}"


def _label(ctx: Context, tracker: Tracker, forge: Forge, station: str, stage: str, item: str, pr: str,
		ref: str) -> list[str]:
	"""Set the name, status and links of the run's workspace; returns what Orca refused."""
	work: list[Item | Change] = [tracker.get(ItemId(item))] if item else []
	work += [forge.get(ChangeId(pr))] if pr else []
	orca, path = Orca(), ctx.repo_root.as_posix()
	refused = {
		"orca worktree set": orca.set_worktree(path, name=_name(_bot(ctx, station), ref, work[0].title), status=STATUS[stage]),
		"orca reference add": orca.add_references(path, [w.url for w in work]),
	}
	return [f"{command}: {why}" for command, why in refused.items() if why]


def show(ctx: Context, tracker: Tracker, forge: Forge, stage: str, item: str, pr: str) -> None:
	"""Label this run's workspace with its work at `stage` (`item`, `pr` or both); nothing outside a run's workspace."""
	station = stations.station_of(ctx.repo_root.name)
	if not station:
		return
	ref = f"#{item}" if item else f"PR #{pr}"
	try:
		warnings = _label(ctx, tracker, forge, station, stage, item, pr, ref)
	except Exception as e:  # noqa: BLE001 a label must never fail the run
		warnings = [f"{type(e).__name__}: {e}"]
	with contextlib.suppress(OSError):
		for why in warnings:
			print(f"factory: warning: workspace not labelled: {why}", file=sys.stderr)
			runlog.append(ctx, station, "-", "ws-warning", "0", f"{ref}: {why}")
