"""has-qa-batch: the QA batch precheck. The `qa:batch` queue (open changes, and merged ones: they are usually merged
already) holds FACTORY_QA_BATCH_SIZE changes, or its oldest has waited over FACTORY_QA_BATCH_MAX_DAYS days. When it is
time it prints the list, one `#<id> <title>` per line, and exits 0; otherwise exit 1."""
from __future__ import annotations

from datetime import datetime

from factory import clock
from factory.context import Context
from factory.errors import Usage
from factory.ports import Change, Forge, Tracker

QUEUE = "qa:batch"


def waited_since(c: Change) -> str:
	return c.merged_at or c.created_at


def queue(forge: Forge) -> list[Change]:
	return sorted(forge.with_flag(QUEUE), key=lambda c: (waited_since(c), c.id))


def run(ctx: Context, tracker: Tracker, forge: Forge, args: list[str], now: datetime | None = None) -> int:
	if args:
		raise Usage("has-qa-batch")
	waiting = queue(forge)
	if not waiting:
		return 1
	age_days = int(((now or clock.now()) - clock.parse(waited_since(waiting[0]))).total_seconds() / 86400)
	if len(waiting) < ctx.cfg.int("FACTORY_QA_BATCH_SIZE", 5) and age_days < ctx.cfg.int("FACTORY_QA_BATCH_MAX_DAYS", 3):
		return 1
	for c in waiting:
		print(f"#{c.id} {c.title}")
	return 0
