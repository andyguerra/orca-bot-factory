"""Whether a model is out of limit, and which model of a fallback chain has its turn (what the scheduler and `factory lane` ask).

codex_limited and fable_limited each return (limited, why): why is the line `factory limited` prints to stderr.
"""
from __future__ import annotations

import datetime
import glob
import json
import os
import time
from typing import Callable


def codex_limited(probe_min: int, root: str | None = None, now: float | None = None) -> tuple[bool, str]:  # noqa: C901 older than the limit (#177)
	"""Limited when Codex is out of limit/credit, usable otherwise.
	Reads every rate_limits record in the latest Codex sessions (~/.codex/sessions), the account the bots share.
	- A reset time in the future: out of limit until then.
	- Out of credit (no reset time): treated as out of limit for `probe_min` minutes from that record;
	  past that time, let Codex try one run (the try writes a new record, so at most one failed run per interval)."""
	probe = probe_min * 60
	root = root or os.path.expanduser("~/.codex/sessions")
	files = sorted(glob.glob(f"{root}/**/*.jsonl", recursive=True), key=os.path.getmtime, reverse=True)[:8]
	now = time.time() if now is None else now

	def ts(v):
		try:
			return datetime.datetime.fromisoformat(v.replace("Z", "+00:00")).timestamp()
		except (ValueError, AttributeError, OSError, OverflowError):  # not a text, or a date Windows cannot convert
			return None
	recs = []  # (time, rate_limits) from every record in the latest sessions
	for f in files:
		with open(f, encoding="utf-8", errors="ignore") as fh:
			for line in fh:
				if '"rate_limits"' not in line:
					continue
				try:
					ev = json.loads(line)
				except (ValueError, RecursionError):  # not JSON, or nested too deep to read
					continue
				stack = [ev]
				rl = None
				while stack:
					o = stack.pop()
					if isinstance(o, dict):
						if isinstance(o.get("rate_limits"), dict):
							rl = o["rate_limits"]
							break
						stack.extend(o.values())
					elif isinstance(o, list):
						stack.extend(o)
				if rl is not None:
					recs.append((ts(ev.get("timestamp", "")) or os.path.getmtime(f), rl))
	if not recs:
		return False, "no codex records, treating it as usable"
	recs.sort(key=lambda r: r[0])

	def hm(t):
		return time.strftime('%H:%M', time.localtime(t))
	# 1) 5-hour / weekly window: take the newest record with window numbers. At >=99% before the reset time means out until then.
	win = next((r for r in reversed(recs) if r[1].get("primary") or r[1].get("secondary")), None)
	if win:
		at, rl = win
		until = 0
		for k in ("primary", "secondary"):
			w = rl.get(k) or {}
			if (w.get("used_percent") or 0) >= 99:
				r = w.get("resets_at") or ((at + w["resets_in_seconds"]) if w.get("resets_in_seconds") else at + probe)
				until = max(until, r)
		if until > now:
			return True, f"codex out of limit until {hm(until)}"
	# 2) Refused with no reset time (e.g. out of credit): rest `probe_min` minutes, then allow one retry run.
	at, rl = recs[-1]
	reached = rl.get("rate_limit_reached_type")
	if reached:
		if now - at < probe:
			return True, f"codex: {reached} (recorded at {hm(at)}); retry in {int((probe-(now-at))/60)+1} minutes"
		return False, f"codex: {reached} is older than {probe//60} minutes, allowing a retry"
	return False, "codex usable"


def fable_limited(probe_min: int, root: str | None = None, now: float | None = None) -> tuple[bool, str]:
	"""Limited when Claude Fable is out of limit, usable otherwise.
	Reads rejected "rate_limit_info" records in the latest Claude Code sessions (~/.claude/projects), the account the bots share.
	- A reset time (resetsAt) in the future: out of limit until then.
	- No reset time: treated as out for `probe_min` minutes from the record, then Fable gets one retry run.
	Only records about Fable ("your Fable limit") or the account-wide limit ("hit your limit") count."""
	probe = probe_min * 60
	root = root or os.path.expanduser("~/.claude/projects")
	now = time.time() if now is None else now
	files = [f for f in glob.glob(os.path.join(root, "*", "*.jsonl")) if now - os.path.getmtime(f) < 8 * 86400]
	files = sorted(files, key=os.path.getmtime, reverse=True)[:200]
	best = None  # (time recorded, expiry time)
	for f in files:
		with open(f, encoding="utf-8", errors="ignore") as fh:
			for line in fh:
				if '"rate_limit_info"' not in line or '"rejected"' not in line:
					continue
				if "your Fable limit" not in line and "hit your limit" not in line:
					continue
				try:
					ev = json.loads(line)
				except (ValueError, RecursionError):  # not JSON, or nested too deep to read
					continue
				stack = [ev]
				rli = None
				while stack:
					o = stack.pop()
					if isinstance(o, dict):
						if isinstance(o.get("rate_limit_info"), dict):
							rli = o["rate_limit_info"]
							break
						stack.extend(o.values())
					elif isinstance(o, list):
						stack.extend(o)
				if not rli or rli.get("status") != "rejected":
					continue
				try:
					at = datetime.datetime.fromisoformat(ev.get("timestamp", "").replace("Z", "+00:00")).timestamp()
				except (ValueError, AttributeError, OSError, OverflowError):  # not a text, or a date Windows cannot convert
					at = os.path.getmtime(f)
				until = rli.get("resetsAt") or (at + probe)
				if best is None or at > best[0]:
					best = (at, until)

	def hm(t):
		return time.strftime('%d/%m %H:%M', time.localtime(t))
	if best and best[1] > now:
		return True, f"fable out of limit until {hm(best[1])}"
	return False, "fable usable"


CHECKS = {"codex": codex_limited, "fable": fable_limited}


def lane_turn(chain: str, mine: str, limited: Callable[[str], bool]) -> int:
	"""Whether a station on model `mine` runs, along a fallback chain such as fable,codex,opus. 0: its turn.
	1: not its turn (an earlier model is still usable, or this one is limited and a later one takes over).
	2: `mine` is not in the chain. The last model of the chain always runs when due."""
	models = chain.split(",")
	for m in models:
		if m == mine:
			return 1 if m != models[-1] and limited(m) else 0
		if not limited(m):
			return 1
	return 2
