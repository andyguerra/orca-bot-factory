"""The bot run log standard, version 1 (factory/spec/bot-run-log-v1.schema.json): one JSON line per event in runs.jsonl.

`words` turns this factory's own station and result names into the standard's shared words (role, outcome, place),
the same table Bot Metrics uses for older lines. A new station or result goes here and into tests/test_runlog.py.
"""
from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from typing import Iterator

from . import host
from .context import Place

_TASK_REF = re.compile(r"^(pr|issue)#[0-9]+$")
_SAME_WORD = {"opened", "moved", "pass", "changes", "failed", "blocked", "merged", "dispatched", "skipped", "stale",
	"released", "dropped", "handed-off", "needs-human"}
_OUTCOME = {"claimed": "claimed", "claimed-rework": "claimed", "noship": "changes", "fail": "failed",
	"deps-error": "failed", "skipped-deps": "skipped", "wip-full": "skipped", "review-full": "skipped", "waiting": "skipped", "skip-grace": "skipped",
	"priority-error": "failed", "join-unknown": "failed", "joins-wait": "skipped", "stale-sha": "stale", "item-unread": "stale",
	"yielded": "released", "escalated": "handed-off", "needs-mouse": "needs-human", "stuck": "needs-human",
	"item-not-closed": "needs-human", "proposed": "opened", "recovered": "released", "recovered-pr": "info"}
_BOARD_PLACE = {"idea": "plan", "design": "plan", "arch": "plan", "ready": "ready", "building": "build",
	"rework": "build", "review": "review", "qa": "qa", "approved": "ship"}


def _role(station: str) -> str:
	if station == "stage":
		return "board"
	if station.startswith("builder"):
		return "build"
	return {"gate": "gate", "review": "review", "reviewer": "review", "qa": "qa", "qa-mouse": "qa", "shipper": "ship",
		"publish": "ship", "nhip": "schedule", "navigator": "plan", "architect": "plan", "designer": "plan"}.get(station, "ops")


def _place(role: str, word: str, outcome: str, ref: str) -> str | None:
	if outcome == "needs-human":
		return "human"
	if role == "board":
		return _BOARD_PLACE.get(word)
	if role == "review":
		return {"pass": "qa", "changes": "build"}.get(outcome, "review")
	if role == "qa":
		return None if outcome in ("dropped", "released") else {"pass": "ship", "changes": "build"}.get(outcome, "qa")
	if role == "ship":
		return "done" if outcome == "merged" else "ship"
	if role == "gate":
		return "build"
	if role == "build":
		if word == "recovered" and ref.startswith("pr#"):
			return "build"
		return {"opened": "review", "recovered": "ready", "recovered-pr": "review"}.get(word, "build")
	return None


def words(station: str, result: str, ref: str) -> tuple[str, str, str | None]:
	"""(role, outcome, place) for a station's result; place is None when the line does not move a pr#/issue# task."""
	word = result.split(":", 1)[0]
	role = _role(station)
	if role == "board":
		outcome = "needs-human" if word == "needs-human" else "moved"
	elif word.startswith("lease-"):
		outcome = "skipped"
	else:
		outcome = _OUTCOME.get(word) or (word if word in _SAME_WORD else "info")
	place = _place(role, word, outcome, ref) if _TASK_REF.match(ref) else None
	return role, outcome, place


def _rounds(n: str) -> int | float:
	try:
		return int(n)
	except ValueError:
		try:
			return float(n)
		except ValueError:
			return 0


def append(ctx: Place, station: str, ref: str, result: str, rounds: str = "0", note: str = "",
		now: datetime | None = None) -> dict:
	"""Write one line. `ws` names the run's worktree (bot-<station>-<time>) so Bot Metrics can tie its tokens to the task;
	`session` is the Orca session id of the chat that ran the command, so `factory where` finds the chat (#76). Orca gives
	ORCA_AGENT_SESSION_ID to every chat, whichever agent it runs (childIdentity in
	src/main/runtime/agent-session/environment/structured-session-child-env.ts; a Codex chat on a shared server gets it
	per thread, src/main/codex/app-server/shared-servers/codex-shared-server-key.ts), and keeps it out of agents in a
	terminal (src/main/ipc/pty/host-env/spawn-env-keys.ts, all in github.com/stablyai/orca)."""
	role, outcome, place = words(station, result, ref)
	t = (now or datetime.now(timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ")
	line: dict = {"schema": "bot-run-log/1", "time": t, "station": station, "ref": ref, "result": result,
		"role": role, "outcome": outcome}
	if place is not None:
		line["place"] = place
	line["rounds"] = _rounds(rounds)
	line["note"] = note
	if ctx.run_name:
		line["ws"] = ctx.run_name
	session = os.environ.get("ORCA_AGENT_SESSION_ID")
	if session:
		line["session"] = session
	host.append_line(ctx.runs, json.dumps(line, ensure_ascii=False, separators=(",", ":")) + "\n")
	return line


def read(ctx: Place) -> Iterator[dict]:
	"""The lines of runs.jsonl, oldest first. A missing file reads as empty, and a line that is not a JSON object is skipped."""
	try:
		text = ctx.runs.read_text(encoding="utf-8")
	except FileNotFoundError:
		return
	for raw in text.splitlines():
		try:
			line = json.loads(raw)
		except ValueError:
			continue
		if isinstance(line, dict):
			yield line
