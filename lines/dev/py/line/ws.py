"""What a run's Orca workspace shows (#68): `<Bot> · #<n> <short title>`, the issue and PR links, and the board status of
the stage the work is at. `factory start` already wrote the station and the chat's session id into its comment.

Only a run's own workspace (a `bot-<station>-<time>` folder, the one `factory start` made) is labelled: the same command run
as a precheck or by a person in the main checkout changes nothing. A refused or failed `orca worktree set` is a warning
in the run log, never a failed command.
"""
from __future__ import annotations

import re
import sys

from factory import runlog, stations
from factory.context import Context
from factory.orca import Orca

# Board status (Orca's default board columns, `orca worktree set --help`) for each stage a run labels its work at: claim
# (building), open-pr and a reviewer's pick (review), QA's pick (qa). Any other stage leaves the workspace as it is.
STATUS = {
	"building": "in-progress",
	"review": "in-review",
	"qa": "in-review",
}

_RUN = re.compile(r"^bot-(.+)-\d{8}T\d{6}$")
_TITLE_MAX = 40


def _bot(ctx: Context, station: str) -> str:
	"""The bot that runs `station` (stations.tsv's first row with that section), or the station itself."""
	try:
		return next((s.bot for s in stations.load(ctx.factory_dir / "stations.tsv") if s.section == station), station)
	except (OSError, ValueError):
		return station


def name(bot: str, item: str, title: str) -> str:
	short = " ".join(title.split())
	if len(short) > _TITLE_MAX:
		short = short[:_TITLE_MAX - 1].rstrip() + "…"
	return f"{bot} · #{item} {short}"


def show(ctx: Context, stage: str, item: str, title: str, pr: str = "") -> None:
	"""Label this run's workspace with the work at `stage`; nothing outside a run's workspace."""
	m = _RUN.match(ctx.repo_root.name)
	if not m or not item or stage not in STATUS:
		return
	station = m[1]
	try:
		why = Orca().set_worktree(ctx.repo_root.as_posix(), name=name(_bot(ctx, station), item, title),
			issue=item if item.isdigit() else "", pr=pr, status=STATUS[stage])
	except Exception as e:  # a label must never fail the run
		why = f"{type(e).__name__}: {e}"
	if why:
		print(f"factory: warning: orca worktree set failed: {why}", file=sys.stderr)
		runlog.append(ctx, station, "-", "ws-warning", "0", f"#{item}: {why}")
