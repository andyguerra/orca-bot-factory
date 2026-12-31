"""Needs you flags that are owed (#163). Orca lets only a bot's own chat write items (src/main/runtime/rpc/methods/
bots-items-caller.ts in github.com/stablyai/orca, v1.4.312), so a flag raised by a plain command, such as `factory ship` on
the scheduler, is refused. It is kept in <state>/owed-flags/, one JSON file per work link, until a chat of Laurie's raises it:
the Medic's run when it starts (`factory start medic`), else the scheduler's alarm run, which the tick starts for a flag
still owed after LATE seconds. Both go through `pay`; the alarm run calls it as `factory raise-owed`. A file that cannot be
read, written or removed is logged and never stops the caller: its own work, such as moving a label, is already done."""
from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

from . import host, orca as orcas
from .context import Context
from .errors import Usage
from .ports import ChangeId, Forge, ItemId, Tracker, Unverified

LATE = 3600           # seconds the Medic has to raise it
ASK_AGAIN = 24 * 3600 # seconds between two alarm runs for the same flag
FIELDS = {"ref", "link", "title", "reason", "at"}  # what `owe` has always written; a flag from before `ask` has none
ALARM = "owed flag:"   # marks the tick's error.log line for it, which is no work for the Medic


def _file(ctx: Context, link: str) -> Path:
	return ctx.state_dir / "owed-flags" / f"{hashlib.sha1(link.encode()).hexdigest()[:16]}.json"


def _write(ctx: Context, flag: dict) -> None:
	p = _file(ctx, flag["link"])
	try:
		p.parent.mkdir(exist_ok=True)
		host.write_atomic(p, json.dumps(flag, ensure_ascii=False) + "\n")
	except OSError as e:
		ctx.log_error(f"owed flag for {flag['link']} could not be written: {e}")


def _remove(ctx: Context, p: Path) -> None:
	try:
		p.unlink(missing_ok=True)
	except OSError as e:
		ctx.log_error(f"owed flag {p} could not be removed: {e}")


def owe(ctx: Context, ref: str, link: str, title: str, reason: str, ask: str = "") -> None:
	"""Keep the flag for the work at `link`. `ref` (pr#<id> or issue#<id>) is what moved to needs-human."""
	_write(ctx, {"ref": ref, "link": link, "title": title, "reason": reason, "ask": ask, "at": int(time.time())})


def drop(ctx: Context, link: str) -> None:
	_remove(ctx, _file(ctx, link))


def flags(ctx: Context) -> list[dict]:
	out = []
	for p in (ctx.state_dir / "owed-flags").glob("*.json"):
		try:
			flag = json.loads(p.read_text(encoding="utf-8"))
			if not isinstance(flag, dict) or not FIELDS <= flag.keys():
				raise ValueError(f"not a flag: {flag!r}")
			out.append(flag)
		except OSError as e:
			ctx.log_error(f"owed flag {p} could not be read: {e}")
		except ValueError as e:  # not one of ours: removed, or every tick would say it again
			ctx.log_error(f"removing owed flag {p}, which is not one: {e}")
			_remove(ctx, p)
	return sorted(out, key=lambda f: f["at"])


def late(ctx: Context, now: int) -> list[dict]:
	"""The flags the Medic has not raised within LATE seconds and no alarm run was started for in the last ASK_AGAIN."""
	return [f for f in flags(ctx) if now - f["at"] >= LATE and now - f.get("asked", 0) >= ASK_AGAIN]


def asked(ctx: Context, flag: dict, now: int) -> None:
	_write(ctx, {**flag, "asked": now})


def _waits(tracker: Tracker, forge: Forge, ref: str) -> bool:
	"""Whether the work `ref` is still open at needs-human."""
	kind, _, id = ref.partition("#")
	if kind == "pr":
		change = forge.get(ChangeId(id))
		return change.state == "open" and "needs-human" in change.stages
	item = tracker.get(ItemId(id))
	return item.open and "needs-human" in item.stages


def pay(ctx: Context, tracker: Tracker, forge: Forge, orca: orcas.Orca | None = None) -> None:
	"""Raise each owed flag on the calling bot's card and forget it; forget one whose work has left needs-human. What cannot
	be read or raised stays owed. One line per flag says which."""
	with host.lock(ctx.state_dir / "owed-flags.lock", 30) as held:
		for f in flags(ctx) if held else ():
			try:
				waits = _waits(tracker, forge, f["ref"])
			except Unverified as e:
				print(f"still owed: {f['link']}: could not read {f['ref']}: {e}")
				continue
			if waits and not orcas.raise_needs_you(orca or orcas.Orca(), f["link"], f["title"], f["reason"], f.get("ask", "")):
				print(f"still owed: {f['link']}")
				continue
			drop(ctx, f["link"])
			print(f"Needs you flag raised: {f['link']}" if waits else f"flag dropped, {f['ref']} has left needs-human: {f['link']}")


def run(ctx: Context, tracker: Tracker, forge: Forge, args: list[str]) -> int:
	if args:
		raise Usage("raise-owed")
	pay(ctx, tracker, forge)
	return 0
