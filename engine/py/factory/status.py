"""The engine state the Bot Factory panel reads and changes, through these commands only (docs/adr/0001-plugin-engine-contract.md):
`factory status --json` (schema in factory/spec/factory-status-v1.schema.json), `factory pause`, `factory resume` and
`factory stations check <file>`."""
from __future__ import annotations

import datetime
import sys
from pathlib import Path
from typing import Callable

from . import setup_bots, stations
from .context import Context
from .errors import Die
from .orca import Orca, walk

SCHEMA = 1


def status(ctx: Context, orca: Orca) -> dict:
	"""`automations` is None when Orca does not answer or FACTORY_MAIN_CHECKOUT is not set yet (a fresh install)."""
	cfg = ctx.cfg
	try:
		mode = setup_bots.scheduler(cfg)
		table = stations.load(ctx.factory_dir / "stations.tsv")
	except (setup_bots.SetupError, ValueError) as e:
		raise Die(str(e)) from e
	main = cfg.get("FACTORY_MAIN_CHECKOUT")
	automations = None
	try:
		listing = orca.automations() if main else None
	except OSError as e:
		print(f"factory: status: could not run Orca: {e}", file=sys.stderr)
		listing = None
	if listing is not None:
		found = {o["name"]: o for o in walk(listing) if isinstance(o.get("name"), str) and o.get("id") is not None}
		names = setup_bots.owned_names(mode, stations.project_name(stations.native_main(main)), table)
		automations = [{"name": n, "id": str(found[n]["id"]), "enabled": found[n].get("enabled") is not False}
			for n in names if n in found]
	nhip = ctx.state_dir / "nhip"
	try:
		last = int((nhip / "last").read_text().strip())
	except (OSError, ValueError):
		last = None
	return {"schema": SCHEMA, "line": cfg.get("FACTORY_LINE"), "scheduler": mode, "automations": automations,
		"paused": (nhip / "paused").is_file(), "last_tick": last, "stations": [{"key": st.key, "bot": st.bot} for st in table]}


def _paused_file(ctx: Context) -> Path:
	try:
		mode = setup_bots.scheduler(ctx.cfg)
	except setup_bots.SetupError as e:
		raise Die(str(e)) from e
	if mode != "nhip":
		raise Die("pause applies to the Nhịp scheduler only")
	return ctx.state_dir / "nhip" / "paused"


def pause(ctx: Context) -> None:
	"""Idempotent: an existing pause keeps its time, which the tick's 24-hour reminder counts from."""
	f = _paused_file(ctx)
	if not f.is_file():
		f.parent.mkdir(parents=True, exist_ok=True)
		f.write_text(f"{datetime.datetime.now(datetime.timezone.utc).isoformat(timespec='seconds')} paused with factory pause\n",
			encoding="utf-8")


def resume(ctx: Context) -> None:
	_paused_file(ctx).unlink(missing_ok=True)


def check_stations(path: Path, bin_dir: Path, find_command: Callable[[str], object]) -> list[str]:
	"""stations.check with the lookups the scheduler uses: a precheck is `factory <command>` or a script in factory/bin, a
	script station's task a factory command."""
	def known(words: tuple[str, ...]) -> bool:
		if words[0] == "factory":
			return len(words) > 1 and find_command(words[1]) is not None
		return (bin_dir / words[0]).is_file()
	return stations.check(path, known, lambda name: find_command(name) is not None)
