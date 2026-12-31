"""Access to GitHub (#170). When a station is due, the tick first checks that git reaches `origin` and that the GitHub
sign-in works. While either fails, no station is dispatched and no slot is used up. The first failure is only recorded in
<state>/nhip/outage; the second in a row alarms once for the outage: the alarm run, a desktop alert, which comes again each
day, and a Needs you flag on the scheduler's bot, which closes when access is back.

The tick writes the flag itself: Orca gives a bot automation's precheck the identity of the bot's Home Chat since v1.4.323
(src/main/automations/dispatch/bot-automation-precheck-env.ts in github.com/stablyai/orca), tried live on 2026-12-27.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import re
import subprocess
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Callable, Mapping, NamedTuple

from . import host, orca as orcas

if TYPE_CHECKING:
	from .tick import Tick

LIMIT = 20  # seconds for each check and for the desktop alert: with one hung Orca call, 90 of the precheck's 120
FILE = "outage"
ALARM = "GitHub access:"  # marks this module's error.log lines, which are no work for the Medic
TITLE = "The factory has stopped: no access to GitHub"
FLAG_MARK = "Raised by the factory's scheduler; it closes when access to GitHub is back."
TODO = {"remote": "Check the internet connection; if it works, run `gh auth login`.", "auth": "Run `gh auth login` in a terminal."}

# No prompt and no window: git's own, Git Credential Manager's (docs/environment.md in
# github.com/git-ecosystem/git-credential-manager), an askpass program's (empty: none), ssh's and gh's.
QUIET = {"GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "0", "GIT_ASKPASS": "", "SSH_ASKPASS_REQUIRE": "never", "GH_PROMPT_DISABLED": "1"}
_TOKEN = re.compile(r"(?:gh[a-z]_|github_pat_)\w+|(?<=://)[^/@\s]+(?=@)")


class Failure(NamedTuple):
	kind: str  # remote (git) or auth (the GitHub sign-in)
	note: str  # the error line, tokens masked


def commands(repo: Path) -> tuple[tuple[str, list[str]], ...]:
	"""git goes first: offline, gh also reports a bad token. `rate_limit` needs a valid token and costs no request."""
	return (("remote", ["git", "-C", str(repo), "ls-remote", "origin", "HEAD"]),
		("auth", ["gh", "api", "rate_limit", "--silent"]))


def _note(text: str, env: Mapping[str, str]) -> str:
	lines = [x.strip() for x in text.splitlines() if x.strip()] or ["no error text"]
	line = next((x for x in lines if x.startswith(("fatal:", "error:", "gh:"))), lines[0])
	for name in ("GH_TOKEN", "GITHUB_TOKEN"):
		if env.get(name):
			line = line.replace(env[name], "***")
	return _TOKEN.sub("***", line)[:300]


def check(repo: Path, env: Mapping[str, str] | None = None, limit: float = LIMIT) -> Failure | None:
	env = os.environ if env is None else env
	for kind, cmd in commands(repo):
		try:
			p = host.run_limited(cmd, limit, env={**os.environ, **env, **QUIET})
		except subprocess.TimeoutExpired:
			return Failure(kind, f"no answer after {limit:g} seconds")
		except OSError as e:
			return Failure(kind, _note(f"could not run {cmd[0]}: {e}", env))
		if p.returncode != 0:
			return Failure(kind, _note(p.stderr, env))
	return None


class Flag:
	"""The Needs you flag for an outage, on the card of the bot whose scheduler this is. Each method answers "", or why not."""

	def __init__(self, orca: orcas.Orca, link: str):
		self.orca, self.link = orca, link

	def up(self, reason: str) -> str:
		return self._why(lambda: orcas.raise_needs_you(self.orca, self.link, TITLE, reason, mark=FLAG_MARK, todo="Nothing runs until then."))

	def down(self) -> str:
		return self._why(lambda: orcas.close_own(self.orca, self.link, FLAG_MARK, "Access to GitHub is back."))

	@staticmethod
	def _why(call: Callable[[], bool]) -> str:
		err = io.StringIO()
		with contextlib.redirect_stderr(err):
			ok = call()
		return "" if ok else " ".join(err.getvalue().split()) or "Orca did not take it"


def _read(path: Path) -> dict | None:
	try:
		d = json.loads(path.read_text(encoding="utf-8"))
		return {"since": int(d["since"]), "fails": int(d["fails"]), "told": str(d["told"]), "flag": bool(d["flag"])}
	except (OSError, ValueError, TypeError, KeyError):
		return None


def _try(t: Tick, what: str, call: Callable[..., str], *args: str, say: bool = True) -> bool:
	"""Whether `call` worked; one that fails or crashes is told to error.log (when `say`) and stops nothing else."""
	try:
		why = call(*args)
	except Exception as e:
		why = f"{type(e).__name__}: {e}"
	if why and say:
		t.err(f"{ALARM} {what}: {why}")
	return not why


def held(t: Tick) -> bool:
	"""Check access; True while it is down and nothing may be dispatched. The record: `since` and `fails` of this outage (0
	fails: it is over and only its flag is left to close), `told` = the day of the last desktop alert, `flag` = it is up."""
	path = t.N / FILE
	rec, fail = _read(path), t.d.access()
	if fail is None:
		if path.exists():
			_back(t, path, rec)
		return False
	if not rec or not rec["fails"]:
		rec = {"since": t.now, "fails": 0, "told": "", "flag": bool(rec and rec["flag"])}
	rec["fails"] += 1
	if rec["fails"] < 2:
		t.put(FILE, json.dumps(rec))
	else:
		_down(t, rec, fail)
	return True


def _down(t: Tick, rec: dict, fail: Failure) -> None:
	today = datetime.fromtimestamp(t.now, t.tz()).strftime("%Y-%m-%d")
	first, remind = not rec["told"], rec["told"] != today
	rec["told"] = today
	t.put(FILE, json.dumps(rec))  # before the alerts, so that a tick cut short does not repeat them
	text = f"{TODO[fail.kind]} ({fail.note})"
	if first:
		t.log("github", f"blocked:{fail.kind}", fail.note)
		t.alarm(f"{ALARM} down since {t.fmt(rec['since'])}, no station runs. {text}", always=True)
	if remind:
		_try(t, "desktop alert", t.d.alert, TITLE, text)
	if not rec["flag"] and _try(t, "Needs you flag", t.d.flag.up, text, say=remind):
		rec["flag"] = True
		t.put(FILE, json.dumps(rec))


def _back(t: Tick, path: Path, rec: dict | None) -> None:
	ended = bool(rec and rec["fails"] and rec["told"])
	if ended:
		t.log("github", "access-back", f"down since {t.fmt(rec['since'])}")
	if rec and (ended or rec["flag"]) and not _try(t, "closing the Needs you flag", t.d.flag.down, say=ended) and rec["flag"]:
		t.put(FILE, json.dumps({**rec, "fails": 0, "told": ""}))  # a later tick tries again
		return
	path.unlink(missing_ok=True)
