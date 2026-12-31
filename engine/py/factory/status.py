"""The engine state the Bot Factory panel reads and changes, through these commands and `factory settings` only (docs/adr/0001-plugin-engine-contract.md):
`factory status --json` (schema in factory/spec/factory-status-v1.schema.json), `factory pause`, `factory resume` and
`factory stations check <file>`."""
from __future__ import annotations

import datetime
import sys
from pathlib import Path
from typing import Callable

from . import config, setup_bots, stations
from .context import Context, Place
from .errors import Die
from .orca import Orca, walk

SCHEMA = 1


def status(ctx: Context, orca: Orca) -> dict:
	"""`automations` is None when Orca does not answer or FACTORY_MAIN_CHECKOUT is not set yet (a fresh install)."""
	cfg = ctx.cfg
	try:
		table = ctx.stations().stations
	except ValueError as e:
		raise Die(str(e)) from e
	mode = cfg.get("FACTORY_SCHEDULER")
	main = "" if "FACTORY_MAIN_CHECKOUT" in cfg.missing() else cfg.get("FACTORY_MAIN_CHECKOUT")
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


def _paused_file(at: Place) -> Path:
	return at.state_dir / "nhip" / "paused"


def pause(at: Place) -> None:
	"""Idempotent: an existing pause keeps its time, which the tick's 24-hour reminder counts from. The older scheduler
	(one automation per station) ignores it."""
	f = _paused_file(at)
	if not f.is_file():
		f.parent.mkdir(parents=True, exist_ok=True)
		f.write_text(f"{datetime.datetime.now(datetime.timezone.utc).isoformat(timespec='seconds')} paused with factory pause\n",
			encoding="utf-8")


def resume(at: Place) -> None:
	_paused_file(at).unlink(missing_ok=True)


def check_stations(path: Path, bin_dir: Path, find_command: Callable[[str], object]) -> list[str]:
	"""stations.check with the lookups the scheduler uses: a precheck is `factory <command>` or a script in factory/bin, a
	script station's task a factory command."""
	def known(words: tuple[str, ...]) -> bool:
		if words[0] == "factory":
			return len(words) > 1 and find_command(words[1]) is not None
		return (bin_dir / words[0]).is_file()
	program = bin_dir.parent / "defaults" / "stations.tsv"
	return stations.check(path, program, known, lambda name: find_command(name) is not None) or [
		p.text for p in config.table_problems(path, program, may_be_empty=False)]
