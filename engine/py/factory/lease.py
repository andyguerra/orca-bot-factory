"""The lease of a station run dispatched by the scheduler: <state>/nhip/<key>.lease, one JSON object.

The scheduler writes it when it dispatches a run: {"at", "slot", "automation_id", "model"}. `at` is the dispatch time in
epoch seconds and is unique per run, so a token "<key>:<at>" names one run's lease. A dispatched run starts only when its
station's lease is its own (`factory start`, #167). The run marks it started before its workspace is made, with the Orca
session it runs in (`session`) and the workspace's folder name (`ws`: the sweep of cleanup.py leaves that one alone), and
releases it when it finishes. A token whose <at> differs from the file's belongs to a run whose create timed out, or to an
older run that was already released (past its TTL, which counts from the return when the computer was off (awake.py), or
its model ran out of limit), so it changes nothing.

<state>/nhip/chats.jsonl keeps the token each chat's run started with, one line per `factory start`, so a run whose station
was given to another run can be told from one started by hand (`lost`).
"""
from __future__ import annotations

import fnmatch
import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from . import host
from .config import Config

# Orca sets it for every command a chat's agent runs (src/main/runtime/agent-session/environment/structured-session-child-env.ts
# in github.com/stablyai/orca); `orca agent read` and `orca bot chats` name the chat by the same id.
SESSION_ENV = "ORCA_AGENT_SESSION_ID"
_KEY = re.compile(r"^[a-z0-9-]+$")


class BadToken(ValueError):
	pass


@dataclass(frozen=True)
class Token:
	key: str
	at: int

	@classmethod
	def parse(cls, s: str) -> "Token":
		key, sep, at = s.partition(":")
		if not key or not _KEY.match(key):
			raise BadToken(f"invalid lease key: {s}")
		if not sep or not at.isdigit():
			raise BadToken(f"lease must look like <key>:<at>: {s}")
		return cls(key, int(at))

	def __str__(self) -> str:
		return f"{self.key}:{self.at}"


def ttl_minutes(cfg: Config, section: str) -> int:
	"""How long a run of the section may hold its lease: the first matching "<glob>=<minutes>" of the setting
	FACTORY_LEASE_TTL, else 60."""
	for p in cfg.get("FACTORY_LEASE_TTL").split():
		pat, _, minutes = p.partition("=")
		if fnmatch.fnmatchcase(section, pat):
			return int(minutes)
	return 60


def path(state_dir: Path, key: str) -> Path:
	return state_dir / "nhip" / f"{key}.lease"


def load(state_dir: Path, key: str) -> dict | None:
	"""The lease's fields, or None when there is no lease or the file is not a lease with a numeric `at`. Raises OSError when
	the file is there but cannot be read: its run may be alive."""
	try:
		d = json.loads(host.retry_held(lambda: path(state_dir, key).read_text(encoding="utf-8")))
	except (FileNotFoundError, ValueError):
		return None
	return d if isinstance(d, dict) and isinstance(d.get("at"), int) else None


def read(state_dir: Path, key: str) -> dict | None:
	"""`load`, with None also for a lease that cannot be read."""
	try:
		return load(state_dir, key)
	except OSError:
		return None


def write(state_dir: Path, key: str, at: int, slot: int, automation_id: str, model: str) -> None:
	p = path(state_dir, key)
	p.parent.mkdir(parents=True, exist_ok=True)
	host.write_atomic(p, json.dumps({"at": at, "slot": slot, "automation_id": automation_id, "model": model},
		separators=(",", ":")) + "\n")


def _mine(d: dict | None, tok: Token) -> dict | None:
	return d if d is not None and d["at"] == tok.at else None


def start(state_dir: Path, tok: Token, now: datetime | None = None, session: str = "", ws: str = "") -> bool:
	"""Mark the run started, in Orca session `session` and workspace folder `ws`, so the scheduler knows it began. False when
	the lease is gone, another run's or cannot be read."""
	d = _mine(read(state_dir, tok.key), tok)
	if d is None:
		return False
	d["started"] = (now or datetime.now(timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ")
	if session:
		d["session"] = session
	if ws:
		d["ws"] = ws
	host.write_atomic(path(state_dir, tok.key), json.dumps(d, separators=(",", ":")) + "\n")
	return True


def done(state_dir: Path, tok: Token) -> bool:
	"""Release the lease so the next tick can dispatch the station again. False when it is gone or another run's."""
	if _mine(load(state_dir, tok.key), tok) is None:
		return False
	host.delete(path(state_dir, tok.key))
	return True


def chats(state_dir: Path) -> Path:
	return state_dir / "nhip" / "chats.jsonl"


def record_chat(state_dir: Path, session: str, token: str) -> None:
	"""Note that Orca session `session` started a run with this lease token, "" for a run without one."""
	host.append_line(chats(state_dir), json.dumps({"session": session, "lease": token}, separators=(",", ":")) + "\n")


def lost(state_dir: Path, session: str) -> Token | None:
	"""The lease this chat's latest run started with, when another run holds that station's lease now. None when nobody else
	holds it, the run had no lease, or either file cannot be read."""
	try:
		lines = chats(state_dir).read_text(encoding="utf-8").splitlines()
	except (OSError, ValueError):
		return None
	token = ""
	for line in lines:
		try:
			d = json.loads(line)
		except ValueError:
			continue
		if isinstance(d, dict) and d.get("session") == session:
			token = str(d.get("lease"))
	try:
		tok = Token.parse(token)
	except BadToken:
		return None
	now = read(state_dir, tok.key)
	return tok if now is not None and now["at"] != tok.at else None


def workspaces(state_dir: Path) -> set[str] | None:
	"""The folder names of the workspaces whose runs hold a lease; None when a lease is there but cannot be read."""
	held = set()
	for f in (state_dir / "nhip").glob("*.lease"):
		d = read(state_dir, f.stem)
		if d is None and f.is_file():
			return None
		if d and d.get("ws"):
			held.add(str(d["ws"]))
	return held
