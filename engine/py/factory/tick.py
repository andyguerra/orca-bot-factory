"""Nhịp (#118), the scheduler: the only precheck of the automation "<project> · Nhịp" (every 5 minutes), replacing one automation per station.

For each station of the station table (stations.py): a new cron slot -> the station's precheck -> a machine slot (~/.orca/bin/slot.sh)
-> a one-off run for the station's bot on the right model of its fallback chain (`orca automations create --once`) -> lease.
A script station (chain `script:-`) has no model: after its precheck its `factory` command starts in the background (script_station.py).
Exit 1: normal, Nhịp spends no model run. Exit 0: alarm (the Nhịp run reads nhip/error.log and tells the owner),
at most once an hour. The automation wraps it (setup_bots.precheck_command), so a missing launcher or a crash (any code
other than 1) also becomes an alarm. Any exception during a tick is written to error.log and becomes an alarm too.
  factory tick --seed   writes .slot = the latest slot for each station that has none (setup-bots calls it when switching
                        to Nhịp, so a job the old schedule just ran is not dispatched again).
State in <state>/nhip/ (not committed): <key>.slot, <key>.lease, <key>.wait, chats.jsonl (lease.py), last, begin, awake (awake.py), outage (access.py), alarm-last, error.log, error.log.lock,
paused, settings-told, stations-told, fetch-failed (since when), fetch-told, tick.lock, and a script station's <key>.log and <key>.run.lock. Tests: engine/tests/test_tick.py runs a Tick in-process with the clock, the table, Orca, the prechecks, the machine
slot and the limit checks replaced by fakes. In a real run the environment can replace some too: TICK_NOW=<epoch>,
FACTORY_STATIONS=<table>, ORCA=<orca command>, SLOT=<slot.sh>, TICK_BUDGET=<seconds>.
"""
from __future__ import annotations

import contextlib
import io
import os
import time
import traceback
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Mapping

from . import access, awake, context, host, lease, limits, notify, owed, runlog, script_station, stations, trackers
from .access import Failure, Flag
from .config import CannotFetch, ConfigError
from .context import Context, Place
from .orca import Orca, last_run_at

_NO_WAIT = 9999999999  # sorts after any real wait: a station that never waited goes after the ones that did
# Seconds from the start of a one-off run's create to the run itself. Orca starts it at `--by`, never before (onceDueAt in
# src/shared/automation-once.ts, automationIsDue in src/main/automations/automation-due-runs.ts, both in
# github.com/stablyai/orca). The run stops when its lease is not on disk yet (`factory start`, #167), and the lease is
# written once the create answers, so this must stay above the time limit of Orca.create (orca.CALL_TIMEOUT).
START_DELAY = 60
FETCH_LIMIT = 20  # seconds
OFFLINE_ALARM = 30 * 60  # seconds the main branch could not be fetched before the owner hears of it
CHAT_QUIET = 45 * 60  # seconds; longer than the 30 minutes Orca itself waits for a run's background work (bot-run-results.ts)


class TickError(Exception):
	"""A failure whose message is the alarm text, not a crash to dump."""


@dataclass
class Deps:
	"""Everything a tick touches outside its own state folder."""
	orca: Orca
	now: int                                   # epoch seconds; the tick's idea of "now"
	table: Path                                # the station table
	precheck: Callable[[list[str]], str | None]  # a station's precheck words (script, arguments) -> its stdout, None = no work
	machine_slot: Callable[[], bool]           # True when the machine may start another run
	fable_limited: Callable[[], bool]
	codex_limited: Callable[[], bool]
	refresh: Callable[[], Context]             # fetch the main branch and read the settings again; ConfigError when either fails
	start_script: Callable[[lease.Token, int, list[str]], object]  # a script station's lease, time limit in minutes and command
	access: Callable[[], Failure | None]       # None: git reaches origin and the GitHub sign-in works
	alert: Callable[[str, str], str]           # a desktop alert's title and text -> "", or why it was not shown
	flag: Flag
	budget: float = 90                         # seconds; stations not reached wait for the next tick (the precheck has 120)
	monotonic: Callable[[], float] = time.monotonic
	wall: Callable[[], float] = time.time      # the real clock: error.log lines and the `--by` time of a one-off run


def run_precheck(bin_dir: Path, words: list[str], factory: Callable[[list[str]], int]) -> str | None:
	"""A station's precheck: exit 0 means there is work, and what it prints may pick the run's effort (Station.effort_for);
	None when there is none. `factory <command>` runs in this process, with no spawn and one GitHub token for every station;
	any other first word is a script in factory/bin, run with Git's bash."""
	if words[0] == "factory":
		out = io.StringIO()
		with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
			return out.getvalue() if factory(words[1:]) == 0 else None
	r = host.run_bash(bin_dir / words[0], *words[1:])
	return r.stdout if r.returncode == 0 else None


def real_deps(ctx: Context, factory: Callable[[list[str]], int], env: Mapping[str, str] | None = None) -> Deps:
	env = os.environ if env is None else env
	bin_dir = ctx.factory_dir / "bin"
	probe = ctx.cfg.int("FACTORY_CODEX_PROBE_MIN")
	slot = Path(env.get("SLOT") or Path.home() / ".orca" / "bin" / "slot.sh")
	return Deps(
		orca=Orca(env.get("ORCA") or None),
		now=int(env["TICK_NOW"]) if env.get("TICK_NOW") else int(time.time()),
		table=Path(env.get("FACTORY_STATIONS") or ctx.table_file),
		precheck=lambda words: run_precheck(bin_dir, words, factory),
		machine_slot=lambda: not slot.is_file() or host.run_bash(slot).returncode == 0,
		fable_limited=lambda: limits.fable_limited(probe)[0],
		codex_limited=lambda: limits.codex_limited(probe)[0],
		refresh=lambda: _with_addresses(ctx, fetch=True),
		start_script=lambda tok, minutes, words: script_station.start(ctx, tok, minutes, words),
		access=lambda: access.check(ctx.repo_root, trackers.load(ctx)[1].sign_in_error, env),
		alert=lambda title, text: notify.show(title, text, timeout=access.LIMIT),
		flag=Flag(Orca(env.get("ORCA") or None), f"https://github.com/{ctx.cfg.get('FACTORY_REPO')}"),
		budget=float(env.get("TICK_BUDGET") or 90),
	)


def _with_addresses(at: Place, fetch: bool = False) -> Context:
	ctx = context.with_settings(at, fetch, FETCH_LIMIT)
	ctx.cfg.require_addresses()
	return ctx


def load(at: Place) -> Context:
	"""The settings as the last fetch left them. When they are broken the tick fetches at once, due or not: it stops at them, so
	a repair merged on GitHub would otherwise never reach this PC."""
	try:
		return _with_addresses(at)
	except ConfigError as broken:
		try:
			return _with_addresses(at, fetch=True)
		except CannotFetch:
			raise broken from None


def _tell_once(at: Place, reason: str) -> int:
	N, reason = at.state_dir / "nhip", " ".join(reason.split())
	told = N / "settings-told"
	if told.is_file() and reason in told.read_text(encoding="utf-8").splitlines():
		return 1
	host.append_line(N / "error.log", f"{datetime.now(timezone.utc):%Y-%m-%dT%H:%M:%SZ} alarm: {reason}\n")
	host.append_line(told, reason + "\n")
	return 0


def settings_broken(at: Place, reason: str) -> int:
	"""A tick that cannot use the settings starts nothing. The reason goes to error.log and raises the alarm (0) once, until the
	settings can be read again: each line there also wakes the Medic."""
	N = at.state_dir / "nhip"
	N.mkdir(parents=True, exist_ok=True)
	with host.lock(N / "tick.lock", 0) as held:
		if not held:
			return 1
		awake.beat(at.state_dir, int(os.environ.get("TICK_NOW") or time.time()), at.log_error)  # the computer is on (#228)
		return _tell_once(at, reason)


def settings_read(at: Place) -> None:
	try:
		host.delete(at.state_dir / "nhip" / "settings-told")
	except OSError as e:
		at.log_error(f"settings-told could not be deleted: {e}")


def _read_int(p: Path, default: int) -> int:
	try:
		return int(p.read_text(encoding="utf-8").strip())
	except (OSError, ValueError):
		return default


class Tick:
	def __init__(self, ctx: Context, deps: Deps):
		self.ctx, self.d = ctx, deps
		self.N = ctx.state_dir / "nhip"
		self.now = deps.now
		self.start = deps.monotonic()
		cfg = ctx.cfg
		self.tzname = cfg.get("FACTORY_TZ")
		self.repo = cfg.get("FACTORY_REPO")
		self.M = stations.native_main(cfg.get("FACTORY_MAIN_CHECKOUT"))
		self.P = stations.project_name(self.M)
		self.alarmed = False
		self.back = 0
		self._tz = None
		self.table: dict[str, stations.Station] = {}  # every station of the table by key, set by slots()
		self.dropped: list[stations.Dropped] = []

	# --- the files of the state folder ---
	def put(self, name: str, value: object) -> None:
		host.write_atomic(self.N / name, f"{value}\n")

	def delete(self, name: str) -> bool:
		"""Delete a state file; one that cannot be deleted is logged and False, so the other stations still get their turn."""
		try:
			host.delete(self.N / name)
			return True
		except OSError as e:
			self.err(f"{name} could not be deleted: {e}")
			return False

	def err(self, msg: str) -> None:
		t = datetime.fromtimestamp(self.d.wall(), timezone.utc)
		host.append_line(self.N / "error.log", f"{t:%Y-%m-%dT%H:%M:%SZ} {msg}\n")

	def _may_alarm(self) -> bool:
		return self.now - _read_int(self.N / "alarm-last", 0) >= 3600

	def alarm(self, reason: str, always: bool = False) -> None:
		"""Reason -> error.log; this tick becomes an alarm if none was raised in the last hour, or `always`."""
		self.err(f"alarm: {reason}")
		if always or self._may_alarm():
			self.put("alarm-last", self.now)
			self.alarmed = True

	def verdict(self) -> int:
		return 0 if self.alarmed else 1

	# --- time ---
	def tz(self):
		if self._tz is None:
			try:
				from zoneinfo import ZoneInfo
				self._tz = ZoneInfo(self.tzname)
			except (ImportError, KeyError, ValueError, OSError) as e:
				raise TickError(f"time zone {self.tzname} cannot be loaded ({type(e).__name__}: {e}); "
					"on Windows run: py -3 -m pip install tzdata") from None
		return self._tz

	def fmt(self, epoch: int) -> str:
		"""dd/mm HH:MM in the table's time zone, the way a run's name and the log show a slot."""
		return datetime.fromtimestamp(epoch, self.tz()).strftime("%d/%m %H:%M")

	def slots(self) -> list[tuple[stations.Station, int]]:
		table = stations.load(self.d.table, self.ctx.program_table)
		self.table = {st.key: st for st in table.stations}
		self.dropped = table.dropped
		return stations.slots(table.stations, self.now, self.tz())

	def lease_minutes(self, key: str) -> int:
		"""A dropped station's section may be unknown: its run, started before the update, keeps the longest limit."""
		if any(d.key == key for d in self.dropped):
			return max([60, *(int(p.partition("=")[2]) for p in self.ctx.cfg.get("FACTORY_LEASE_TTL").split())])
		return lease.ttl_minutes(self.ctx.cfg, self.table[key].section if key in self.table else "")

	# --- entry points ---
	def run(self, seed: bool = False) -> int:
		"""One tick, alone: 1 normal, 0 alarm. If another tick holds the lock, stop quietly with 1 (--seed waits up to 30 s)."""
		self.N.mkdir(parents=True, exist_ok=True)
		with host.lock(self.N / "tick.lock", 30 if seed else 0) as held:
			if not held:
				return 1
			try:
				if seed:
					return self._seed()
				self.back = awake.beat(self.ctx.state_dir, self.now, self.err)
				return self._tick()
			except TickError as e:
				self.alarm(str(e))
			except ConfigError as e:  # the main branch just fetched has broken settings
				self.put("last", self.now)
				return min(_tell_once(self.ctx, str(e)), self.verdict())
			except Exception as e:  # noqa: BLE001 logged, and the tick becomes an alarm
				where = traceback.extract_tb(e.__traceback__)[-1]
				self.err(f"error: {type(e).__name__}: {e} at {Path(where.filename).name}:{where.lineno}")
				self.alarm("factory tick failed midway")
			return self.verdict()

	def seed(self) -> None:
		"""For setup-bots: write the missing .slot files. Waits up to 30 s for a running tick; raises when it cannot."""
		self.N.mkdir(parents=True, exist_ok=True)
		with host.lock(self.N / "tick.lock", 30) as held:
			if not held:
				raise TickError("a tick has run for over 30 seconds; try again")
			self._seed()

	def _seed(self) -> int:
		for st, s in self.slots():
			if not (self.N / f"{st.key}.slot").is_file():
				self.put(f"{st.key}.slot", s)
		return 0

	def _tick(self) -> int:
		N = self.N
		rows = self.slots()

		paused = N / "paused"
		if paused.is_file():  # paused by the owner; after 24 hours remind once
			told = N / "paused-told"
			if (self.now - paused.stat().st_mtime) // 60 > 1440 and not told.is_file():
				told.touch()
				self.alarm(f"Nhịp paused for over 24 hours ({paused})")
			return self.verdict()
		self.delete("paused-told")
		# The previous tick started but never finished (hung, or cut by Orca after 120 seconds): alarm. A sleeping machine starts no tick, so no false alarm.
		b, last = _read_int(N / "begin", 0), _read_int(N / "last", 0)
		if b > last:
			self.alarm(f"tick at {self.fmt(b)} did not finish (hung or over the precheck time)")
		self.put("begin", self.now)

		# A station is due when its slot is newer than its .slot. Stations waiting for a machine slot (.wait holds when the
		# wait began) go first, longest wait first; the rest in table order (K8: no station loses the machine slot forever).
		due = []
		for i, (st, s) in enumerate(rows):
			if s > _read_int(N / f"{st.key}.slot", 0):
				due.append((_read_int(N / f"{st.key}.wait", _NO_WAIT), i, st, s))
			else:
				self.delete(f"{st.key}.wait")
		due.sort(key=lambda t: (t[0], t[1]))

		held = bool(due) and access.held(self)
		# Model limits: read once per tick, only when a station is due or a lease exists (the rules of `factory lane`).
		lim = {"fable": False, "codex": False}
		if due or any(N.glob("*.lease")):
			lim["fable"] = self._limited("fable", self.d.fable_limited)
			lim["codex"] = self._limited("codex", self.d.codex_limited)
		# A hung git and a hung Orca may have used up an outage's tick: what is left is for its alarm to get out.
		if not held or (not self.alarmed and self.d.monotonic() - self.start < self.d.budget):
			self._release_leases(lim)
		if not held:
			self._dispatch_due(due, lim)
			self._alarm_dropped()  # told once, so not while the run that tells it may have no network
			self._alarm_owed_flags()  # its run reads GitHub
		self.put("last", self.now)
		return self.verdict()

	def _dispatch_due(self, due: list[tuple[int, int, stations.Station, int]], lim: dict[str, bool]) -> None:
		N = self.N
		noslot, fresh = False, None
		for _, _, st, s in due:
			if (N / f"{st.key}.lease").is_file():  # the previous run is still going: no duplicate dispatch, .slot unchanged
				continue
			if self.now - s > st.grace * 60:
				self.put(f"{st.key}.slot", s)
				self.delete(f"{st.key}.wait")
				self.log(st.key, "skip-grace", f"slot {self.fmt(s)}")
				continue
			if noslot and not st.script:
				self._wait(st)
				continue
			if self.d.monotonic() - self.start >= self.d.budget:
				break
			fresh = self._refresh() if fresh is None else fresh
			if not fresh:  # the slot stays: the next tick tries again, within the station's grace
				continue
			try:
				if self._dispatch(st, s, lim) == "no-slot":
					noslot = True
			except Exception as e:  # noqa: BLE001 logged, and the other stations still run
				where = traceback.extract_tb(e.__traceback__)[-1]
				self.err(f"station {st.key}: error {type(e).__name__}: {e} at {Path(where.filename).name}:{where.lineno}")
				self.alarm(f"station {st.key} failed (code 2)")

	def _refresh(self) -> bool:
		"""Fetch the main branch, so that what starts now goes by its rules as they are. False when it can't be fetched: nothing
		starts. That is told once, when the first failure in a row is OFFLINE_ALARM old, and until then nothing goes to
		error.log, where each line wakes the Medic. Time the computer was off does not count."""
		failed, told = self.N / "fetch-failed", self.N / "fetch-told"
		try:
			self.ctx = self.d.refresh()
		except CannotFetch as e:
			if not failed.is_file():
				self.put(failed.name, self.now)
			since = max(_read_int(failed, self.now), self.back)
			if self.now - since >= OFFLINE_ALARM and not told.is_file() and self._may_alarm():
				told.touch()
				self.alarm(f"nothing starts since {self.fmt(since)}: {' '.join(str(e).split())}")
			return False
		except ConfigError:  # fetched, but broken
			self._online()
			raise
		self._online()
		return True

	def _online(self) -> None:
		for name in ("fetch-failed", "fetch-told"):
			self.delete(name)

	def _alarm_dropped(self) -> None:
		"""Report each station that does not start once, until its row or the program's table changes: every line in error.log
		also wakes the Medic."""
		told = self.N / "stations-told"
		before = told.read_text(encoding="utf-8").splitlines() if told.is_file() else []
		now = [d.why for d in self.dropped]
		new = [why for why in now if why not in before]
		if new and not (self.alarmed or self._may_alarm()):
			return
		for why in new:
			self.alarm(why)
		if now:
			host.write_atomic(told, "".join(f"{why}\n" for why in now))
		else:
			self.delete(told.name)

	def _alarm_owed_flags(self) -> None:
		"""A Needs you flag the Medic has not raised in time: the alarm run, a chat of Laurie's, does it (owed.py)."""
		flags = owed.late(self.ctx, self.now)
		if not flags or not (self.alarmed or self._may_alarm()):
			return
		links = ", ".join(f["link"] for f in flags)
		self.alarm(f"{owed.ALARM} {links} waits on the owner and has no Needs you flag in Orca")
		for f in flags:
			owed.asked(self.ctx, f, self.now)

	def log(self, key: str, result: str, note: str) -> None:
		runlog.append(self.ctx, "nhip", key, result, "0", note)

	def _wait(self, st: stations.Station) -> None:
		w = self.N / f"{st.key}.wait"
		if not w.is_file():
			self.put(w.name, self.now)

	def _limited(self, model: str, check: Callable[[], bool]) -> bool:
		try:
			return bool(check())
		except Exception as e:  # noqa: BLE001 a check that fails to run counts as usable, as a failing script did
			self.ctx.log_error(f"factory tick: could not check the limit of {model}, taken as usable: {type(e).__name__}: {e}")
			return False

	# --- leases ---
	def _release_leases(self, lim: dict[str, bool]) -> None:  # noqa: C901 older than the limit (#177)
		"""Release a lease: (b) past the station's TTL, (c') after 5 minutes, the run fired but Orca skipped it
		(skipped_*/dispatch_failed, e.g. bot paused): release with `lease-skipped`. (c) the run has not started after 15
		minutes: not fired (still listed, lastRunAt empty: remove it) or no longer listed; fired but not marked started is
		kept until the TTL. (d) the run's model is out of limit (that run died of the limit; the next model takes it this
		tick). (e) a started run whose own chat (the lease's `session`) has ended (Orca.chat_state) and stayed quiet for
		CHAT_QUIET has died or was closed without releasing its lease: release with `lease-ended`. A chat that waits on an
		unanswered question or approval has not ended (#151). The automation is no sign of an end: Orca calls a run
		`completed` when its turn ends (src/main/bots/bot-run-results.ts in github.com/stablyai/orca) and then removes it
		(removeFinishedWait in src/main/automations/automation-due-runs.ts), while a run waiting on a background command ends
		its turn and wakes again. No session in the lease, or no clear answer: kept until the TTL.
		(a) is `factory lease done`. A script station's run releases its own lease, also at its time limit; here only when it
		died before that: logged as `failed`.
		Every limit on a model's run counts from the later of its own start and `back`, when the computer was last back
		(awake.py, #228): a run cannot start, work or end while it is off. Orca resumes the chats it cut when it launches
		(src/main/runtime/agent-session/lifecycle/structured-agent-session-launch-continuation.ts in github.com/stablyai/orca);
		whether that is before or after the first tick is not confirmed, and the rule holds in either order."""
		listing: dict[str, str] | None = None  # id -> lastRunAt from automations list, read once; None means the read failed (no release under rule c)
		listing_read = False
		for f in sorted(self.N.glob("*.lease")):
			key = f.name[:-len(".lease")]
			try:
				d = lease.load(self.ctx.state_dir, key)
			except OSError as e:
				self.err(f"lease {key} could not be read, kept: {e}")
				continue
			if d is None or d["at"] < 0:
				if f.is_file() and self.delete(f.name):
					self.err(f"lease {key} broken, released")
				continue
			at, id_, model, started = d["at"], str(d.get("automation_id") or ""), str(d.get("model") or ""), d.get("started")
			if model == stations.SCRIPT:
				try:
					if self.now - at > 60 and script_station.died(self.ctx.state_dir, lease.Token(key, at)):  # 60 s: it may still be starting
						self.log(key, "failed", "the run stopped before it finished (killed, or the computer restarted)")
				except OSError as e:
					self.err(f"{f.name} could not be deleted: {e}")
				continue
			st = self.table.get(key)
			ttl = self.lease_minutes(key)
			ran = self.now - max(at, self.back)
			why, note = "", ""
			if ran > ttl * 60:
				why = "ttl"
			elif not started and ran > 300:
				if not listing_read:
					listing_read = True
					raw = self.d.orca.automations()
					listing = last_run_at(raw) if raw is not None else None
				if listing is None:
					pass
				elif listing.get(id_) not in (None, ""):
					# Fired but not started: ask Orca what happened to it. If Orca skipped it (the bot or all of Orca paused, could
					# not dispatch), no session runs: release at once and remove the run, or the station sits idle until the TTL
					# (2-4 hours) after the bot is turned back on. Really running (forgot to pass <lease>) or unreadable: keep until the TTL.
					status, code = self.d.orca.last_run(id_)
					if status.startswith("skipped_") or status == "dispatch_failed":
						why, note = "skipped", f"{status} {code}".strip()
						if not self.d.orca.remove(id_):
							self.err(f"could not remove run {id_} of {key}")
				elif ran > 900:
					why = "unstarted"
					if listing.get(id_) == "" and not self.d.orca.remove(id_):  # listed, never fired: remove it
						self.err(f"could not remove run {id_} of {key}")
			elif lim.get(model):
				why = "limited"
			elif started and st and d.get("session") and ran > CHAT_QUIET:
				idle = self.d.orca.chat_idle_since(st.bot, str(d["session"]))
				if idle is not None and self.now - idle > CHAT_QUIET:
					why = "ended"
			if why and self.delete(f.name):
				self.log(key, f"lease-{why}", f"{model} {id_}" + (f" ({note})" if note else ""))

	# --- one station ---
	def _dispatch(self, st: stations.Station, s: int, lim: dict[str, bool]) -> str:
		"""Precheck -> machine slot -> model -> create -> lease -> .slot. Returns "no-slot" when the machine has no slot."""
		report = self.d.precheck(list(st.precheck)) if st.precheck else ""
		if report is None:  # no work: the slot is used up
			self.put(f"{st.key}.slot", s)
			self.delete(f"{st.key}.wait")
			return "ok"
		if st.script:
			self._start_script(st, s)
			return "ok"
		if not self.d.machine_slot():
			self._wait(st)
			return "no-slot"
		last = len(st.chain) - 1  # the first model not out of limit; the last always runs
		link = next(c for i, c in enumerate(st.chain) if i == last or not lim.get(c.label))
		prompt = stations.run_prompt(self.P, self.M, self.repo, st.section, st.task, f"{st.key}:{self.now}")
		by = datetime.fromtimestamp(self.d.wall() + START_DELAY, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
		effort = st.effort_for(report)
		made = self.d.orca.create(bot=st.bot, name=f"{self.P} · {st.name} · {self.fmt(s)}",
			agent="codex" if link.label == "codex" else "claude", model=link.model, effort=effort, prompt=prompt,
			timezone=self.tzname, by=by)
		if not made.id:
			self.err(f"station {st.key}: automations create returned no id: {' '.join(made.err.split())[:300]}")
			return "ok"
		lease.write(self.ctx.state_dir, st.key, self.now, s, made.id, link.label)
		self.put(f"{st.key}.slot", s)
		self.delete(f"{st.key}.wait")
		self.log(st.key, "dispatched", f"{link.label} {link.model} {made.id} effort={effort}")
		return "ok"

	def _start_script(self, st: stations.Station, s: int) -> None:
		"""Start a script station's command and leave it running: no machine slot, no Orca automation. The slot is used up even
		when it cannot start, or every tick within the grace would try and log again."""
		tok = lease.Token(st.key, self.now)
		lease.write(self.ctx.state_dir, st.key, self.now, s, "", stations.SCRIPT)
		self.put(f"{st.key}.slot", s)
		self.log(st.key, "dispatched", f"script {st.task}")
		try:
			self.d.start_script(tok, lease.ttl_minutes(self.ctx.cfg, st.section), st.task.split() or ["-"])
		except OSError as e:
			lease.done(self.ctx.state_dir, tok)
			self.log(st.key, "failed", f"could not start factory {st.task}: {e}")
