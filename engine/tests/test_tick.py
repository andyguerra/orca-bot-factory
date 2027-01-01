"""The scheduler (Nhịp, #118): `factory tick` run in-process with a fake clock, a fake station table and a fake Orca, machine
slot, prechecks and limit checks, in a temp repo that holds a copy of the installed factory/. No network, no real automations."""
from __future__ import annotations

import contextlib
import dataclasses
import io
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

from factory import awake, cli, github, host, lease, limits, orca, script_station, setup_bots, stations, tick, workspace
from factory.config import CannotFetch, ConfigError
from factory.errors import Die
from factory.orca import ChatState, Orca
from factorytest import TempRepo
from fakes import FakeOrca

TZ = ZoneInfo("Asia/Ho_Chi_Minh")
HEADER = "#key\tbot\tname\tchain\teffort\tcron\tgrace\tprecheck\tsection\ttask\n"
QA = "qa|Big Head|QA|codex:gpt-x,opus:opus|high|*/15 * * * *|10|pre-yes.sh|qa|-"
REVIEW = "rv|Gilfoyle|Review|fable:claude-fable,codex:gpt-x,opus:opus|high|*/10 * * * *|10|pre-yes.sh|reviewer|-"
DIGEST = "digest|Laurie|Digest|sonnet:sonnet|low|0 21 * * *|720|-|shipper|only run factory digest"


def at(s: str) -> int:
	"""Epoch of "2026-11-30 10:03" in the time zone of the station table's cron column."""
	return int(datetime.strptime(s, "%Y-%m-%d %H:%M").replace(tzinfo=TZ).timestamp())


class Rig:
	"""A temp install, its state folder, and the fakes a tick is handed. `reset` makes it new again between tests."""

	def __init__(self):
		self.repo = TempRepo()
		self.M = f"{self.repo.tmp.as_posix()}/acme-app"
		self.P = "acme-app"
		self.repo.append_config(f'FACTORY_REPO="acme/app"\nFACTORY_MAIN_CHECKOUT="{self.M}"\nFACTORY_TZ="Asia/Ho_Chi_Minh"\n'
			'FACTORY_LEASE_TTL="builder-*=240 reviewer=120 qa=120"\n')
		self.ctx = self.repo.ctx()
		self.state = self.ctx.state_dir
		self.N = self.state / "nhip"
		self.table_path = self.repo.tmp / "stations.tsv"
		self.reset()

	def close(self) -> None:
		self.repo.__exit__()

	def reset(self) -> None:
		shutil.rmtree(self.N, ignore_errors=True)
		self.N.mkdir(parents=True)
		self.ctx.runs.write_text("", encoding="utf-8")
		self.orca = FakeOrca()
		self.fable = self.codex = False  # out of limit
		self.machine_slots = 99          # how many more runs the machine lets start
		self.prechecks: list[list[str]] = []
		self.report = ""                 # what pre-yes.sh prints
		self.table()

	def table(self, *rows: str) -> None:
		self.table_path.write_text(HEADER + "".join(r.replace("|", "\t") + "\n" for r in rows), encoding="utf-8", newline="\n")

	def _precheck(self, words: list[str]) -> str | None:
		self.prechecks.append(words)
		return self.report if words[0] == "pre-yes.sh" else None

	def _machine_slot(self) -> bool:
		if self.machine_slots <= 0:
			return False
		self.machine_slots -= 1
		return True

	def deps(self, when: str, **over) -> tick.Deps:
		d = tick.Deps(orca=self.orca, now=at(when), table=self.table_path, precheck=self._precheck,
			machine_slot=self._machine_slot, fable_limited=lambda: self.fable, codex_limited=lambda: self.codex,
			refresh=lambda: self.ctx,
			start_script=lambda tok, minutes, words: script_station.start(self.ctx, tok, minutes, words), monotonic=lambda: 0.0,
			access=lambda: None, alert=lambda title, text: "", flag=None)
		return dataclasses.replace(d, **over)

	def tick(self, when: str, seed: bool = False, **over) -> int:
		return tick.Tick(self.ctx, self.deps(when, **over)).run(seed=seed)

	def ticks(self, first: str, last: str, minutes: int = 5) -> None:
		for now in range(at(first), at(last) + 1, minutes * 60):
			tick.Tick(self.ctx, self.deps(first, now=now)).run()

	# --- the state folder, as a test reads and sets it ---
	def setslot(self, key: str, when: str) -> None:
		(self.N / f"{key}.slot").write_text(f"{at(when)}\n")

	def slot(self, key: str) -> int:
		return int((self.N / f"{key}.slot").read_text())

	def lease(self, key: str, when: str, model: str, started: bool = False) -> None:
		lease.write(self.state, key, at(when), at(when), "auto-old", model)
		if started:
			lease.start(self.state, lease.Token(key, at(when)))

	def has_lease(self, key: str) -> bool:
		return (self.N / f"{key}.lease").is_file()

	def runs(self, result: str | None = None) -> list[dict]:
		lines = [json.loads(x) for x in self.ctx.runs.read_text(encoding="utf-8").splitlines() if x.strip()]
		return [x for x in lines if x["station"] == "nhip" and (result is None or x["result"] == result)]

	def creates(self) -> int:
		return len(self.orca.created)

	def created(self, i: int) -> dict:
		return self.orca.created[i - 1]

	@contextlib.contextmanager
	def refused(self, method: str, name: str):
		"""Path.<method> on the state file `name` is refused, at once and for good, as if another process held it."""
		real = getattr(Path, method)

		def call(p, *args, **kw):
			if p.name == name:
				raise PermissionError(13, "in use", str(p))
			return real(p, *args, **kw)

		with mock.patch.object(host, "WINDOWS", False), mock.patch.object(Path, method, call):
			yield

	def error_log(self) -> str:
		p = self.N / "error.log"
		return p.read_text(encoding="utf-8") if p.is_file() else ""


class TickCase(unittest.TestCase):
	@classmethod
	def setUpClass(cls):
		cls.rig = Rig()

	@classmethod
	def tearDownClass(cls):
		cls.rig.close()

	def setUp(self):
		self.r = self.rig
		self.r.reset()


class DispatchTest(TickCase):
	def test_no_work_exits_1_and_records_the_slot(self):
		"""K7 no work: exits 1 | K7 creates no run | K7 a slot without work is still recorded"""
		r = self.r
		r.table("qa|Big Head|QA|codex:gpt-x,opus:opus|high|*/15 * * * *|10|pre-no.sh|qa|-")
		r.setslot("qa", "2026-11-30 09:45")
		self.assertEqual(1, r.tick("2026-11-30 10:03"))
		self.assertEqual(0, r.creates())
		self.assertEqual(at("2026-11-30 10:00"), r.slot("qa"))

	def test_dispatch_once_on_the_first_model(self):
		"""dispatch: tick still exits 1 | dispatches exactly 1 run | run uses codex | one-off run for the right bot | prompt has
		Lease <key>:<at> | has --once --by | lease records id and model | runs.jsonl dispatched | next tick, same slot: no second dispatch"""
		r = self.r
		r.table(QA)
		r.setslot("qa", "2026-11-30 09:45")
		self.assertEqual(1, r.tick("2026-11-30 10:03"))
		self.assertEqual(1, r.creates())
		c = r.created(1)
		self.assertEqual(("codex", "gpt-x", "high"), (c["agent"], c["model"], c["effort"]))
		self.assertEqual("Big Head", c["bot"])
		self.assertEqual(f"{r.P} · QA · 30/11 10:00", c["name"])
		tok = f"qa:{at('2026-11-30 10:03')}"
		cmd = f"{r.M}/factory/bin/{stations.LAUNCHER} start qa {tok}"
		self.assertEqual(f"Project: {r.P} ({r.M}, GitHub acme/app). Station: qa. Follow {r.M}/factory/RUN.md. Lease: {tok}. "
			"Start with this one command; its first line WORKTREE=<path> is this run's worktree, then it prints "
			f"everything this station must read: {cmd}", c["prompt"])
		self.assertRegex(c["by"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")  # a one-off run, to start within the minute
		self.assertEqual("", c.get("trigger", ""))
		self.assertEqual("Asia/Ho_Chi_Minh", c["timezone"])
		got = lease.read(r.state, "qa")
		self.assertEqual(("auto-1", "codex"), (got["automation_id"], got["model"]))
		self.assertEqual(1, len(r.runs("dispatched")))
		self.assertEqual("codex gpt-x auto-1 effort=high", r.runs("dispatched")[0]["note"])
		(r.N / "qa.lease").unlink()
		r.tick("2026-11-30 10:08")
		self.assertEqual(1, r.creates())

	def test_codex_out_of_limit_goes_to_opus(self):
		"""K3 codex out of limit -> opus"""
		r = self.r
		r.table(QA)
		r.codex = True
		r.tick("2026-11-30 10:03")
		self.assertEqual(("claude", "opus"), (r.created(1)["agent"], r.created(1)["model"]))

	def test_three_model_chain(self):
		"""fable out -> codex | both out -> opus | none out -> fable"""
		r = self.r
		r.table(REVIEW)
		r.fable = True
		r.tick("2026-11-30 10:01")
		self.assertEqual(("codex", "gpt-x"), (r.created(1)["agent"], r.created(1)["model"]))
		r.reset()
		r.table(REVIEW)
		r.fable = r.codex = True
		r.tick("2026-11-30 10:01")
		self.assertEqual(("claude", "opus"), (r.created(1)["agent"], r.created(1)["model"]))
		r.reset()
		r.table(REVIEW)
		r.tick("2026-11-30 10:01")
		self.assertEqual(("claude", "claude-fable"), (r.created(1)["agent"], r.created(1)["model"]))

	def test_precheck_gets_its_arguments(self):
		r = self.r
		r.table("a|Dinesh|A|opus:opus|high|*/10 * * * *|10|pre-yes.sh opus x|builder-opus|-")
		r.tick("2026-11-30 10:01")
		self.assertEqual([["pre-yes.sh", "opus", "x"]], r.prechecks)

	def test_daily_job_catches_up_once(self):
		"""K5 20:00 not due yet | K5 awake 23:10: Digest dispatched | K5 prompt carries the task | K5 exactly once"""
		r = self.r
		r.table(DIGEST)
		r.setslot("digest", "2026-11-29 21:00")
		r.tick("2026-11-30 20:00")
		self.assertEqual(0, r.creates())
		r.tick("2026-11-30 23:10")
		self.assertEqual(1, r.creates())
		self.assertIn(f"Station: shipper. Follow {r.M}/factory/RUN.md. Task for this run: only run factory digest. "
			f"Lease: digest:{at('2026-11-30 23:10')}. Start with", r.created(1)["prompt"])
		(r.N / "digest.lease").unlink()
		r.tick("2026-11-30 23:15")
		self.assertEqual(1, r.creates())

	def test_slot_older_than_grace_is_skipped_once(self):
		"""daily slot over 720 minutes: no dispatch | skip-grace logged | skip-grace logged once"""
		r = self.r
		r.table(DIGEST)
		r.setslot("digest", "2026-11-28 21:00")
		r.tick("2026-11-30 09:05")
		self.assertEqual(0, r.creates())
		self.assertEqual(1, len(r.runs("skip-grace")))
		self.assertEqual("slot 29/11 21:00", r.runs("skip-grace")[0]["note"])
		r.tick("2026-11-30 09:10")
		self.assertEqual(1, len(r.runs("skip-grace")))

	def test_no_ship_while_asleep_overnight(self):
		"""K4 02:00 no run | K4 07:55 still none | K4 08:01 Ship runs again"""
		r = self.r
		r.table("ship|Laurie|Ship|sonnet:sonnet|low|*/15 8-23 * * *|10|pre-yes.sh|shipper|-",
			"liaison|Jared|Marketing update|opus:opus|medium|0 9-21 * * *|10|pre-yes.sh|jared|-")
		r.setslot("ship", "2026-11-30 23:30")
		r.setslot("liaison", "2026-11-30 21:00")
		r.tick("2026-12-01 02:00")
		self.assertEqual(0, r.creates())
		r.tick("2026-12-01 07:55")
		self.assertEqual(0, r.creates())
		r.tick("2026-12-01 08:01")
		self.assertEqual(1, r.creates())

	def test_chain_label_without_model_uses_the_label(self):
		r = self.r
		r.table("a|Dinesh|A|opus|high|*/10 * * * *|10|-|builder-opus|-")
		r.tick("2026-11-30 10:01")
		self.assertEqual(("claude", "opus"), (r.created(1)["agent"], r.created(1)["model"]))


def orca_saying(read, show=None, *, active: int = 5000, listed: str = "chat-1") -> Orca:
	"""An Orca (1.4.323) that answers for chat `chat-1`. `read`: its turn state, None for none. `show`: the states of the places
	it is open in, the one updated last at the end. Either can be an error code, as `!<code>`, or an exception to raise. The bot's
	chat list has `listed`, last active at `active` (milliseconds)."""
	def run(*args: str, **kw) -> subprocess.CompletedProcess:
		said = {"read": read, "show": show}.get(args[1])
		if isinstance(said, Exception):
			raise said
		if isinstance(said, str) and said.startswith("!"):
			return subprocess.CompletedProcess(args, 1, json.dumps({"ok": False, "error": {"code": said[1:], "message": "no"}}), "")
		result = {"orcaSessionId": "chat-1", "kind": "chat"}
		if args[1] == "read":
			result |= {"entries": [], **({"state": said} if said else {})}
		elif args[1] == "show":
			result["places"] = [{"state": s, "updatedAt": i} for i, s in enumerate(said)]
		else:
			result = {"chats": [{"id": "chat-0", "lastActivityAt": 9000}, {"id": listed, "lastActivityAt": active}]}
		return subprocess.CompletedProcess(args, 0, json.dumps({"result": result}), "")
	orca = Orca("orca")
	orca.run = run
	return orca


class ChatStateTest(unittest.TestCase):
	"""Orca.chat_state: one test for each line of the rule in #151."""

	def check(self, want: ChatState, *cases: tuple) -> None:
		for case in cases:
			with self.subTest(case=case):
				self.assertIs(want, orca_saying(*case).chat_state("chat-1"))

	def test_a_turn_that_runs_or_waits_on_a_person_is_live(self):
		self.check(ChatState.LIVE, ("working",), ("blocked",), ("waiting",))

	def test_a_turn_that_is_done_has_ended(self):
		self.check(ChatState.ENDED, ("done",))

	def test_without_a_turn_state_one_live_place_is_enough(self):
		self.check(ChatState.LIVE, (None, ["working"]), (None, ["blocked"]), (None, ["waiting"]))
		self.check(ChatState.LIVE, (None, ["working", "done"]))  # only the place updated earlier is working

	def test_without_a_turn_state_a_chat_open_nowhere_or_only_done_has_ended(self):
		self.check(ChatState.ENDED, (None, []), (None, ["done"]), (None, ["done", "done"]))

	def test_a_chat_orca_does_not_know_is_told_apart(self):
		self.check(ChatState.UNKNOWN_CHAT, ("!agent_unknown",), (None, "!agent_unknown"))

	def test_a_failed_late_or_unreadable_answer_is_no_answer(self):
		late = subprocess.TimeoutExpired("orca", 15)
		self.check(ChatState.NO_ANSWER, ("!agent_unavailable",), (late,), (OSError("no orca"),), ("resting",),
			(None, "!agent_unavailable"), (None, late), (None, ["done", "resting"]))


class ChatIdleTest(unittest.TestCase):
	"""Orca.chat_idle_since: the last activity (in seconds) of a chat that has ended, and None for any other."""

	def test_only_a_chat_that_has_ended_is_idle(self):
		self.assertEqual(5.0, orca_saying("done").chat_idle_since("Dinesh", "chat-1"))
		self.assertEqual(5.0, orca_saying(None, []).chat_idle_since("Dinesh", "chat-1"), "no turn state, and open nowhere")
		self.assertIsNone(orca_saying(None, ["waiting"]).chat_idle_since("Dinesh", "chat-1"), "no turn state: it waits on a question")
		for code in "!agent_unknown", "!agent_unavailable":
			self.assertIsNone(orca_saying(code).chat_idle_since("Dinesh", "chat-1"), code)

	def test_a_chat_missing_from_the_bots_list_is_no_answer(self):
		self.assertIsNone(orca_saying("done", listed="chat-2").chat_idle_since("Dinesh", "chat-1"))


class LeaseTest(TickCase):
	def setUp(self):
		super().setUp()
		self.r.table(QA)

	def test_live_lease_blocks_dispatch(self):
		"""K6 lease held: no dispatch | K6 .slot unchanged"""
		r = self.r
		r.setslot("qa", "2026-11-30 09:45")
		r.lease("qa", "2026-11-30 09:50", "codex", started=True)
		r.tick("2026-11-30 10:03")
		self.assertEqual(0, r.creates())
		self.assertEqual(at("2026-11-30 09:45"), r.slot("qa"))

	def test_started_run_is_never_released_by_the_unstarted_rules(self):
		"""started minute 20: no dispatch | started minute 20: lease kept"""
		r = self.r
		r.setslot("qa", "2026-11-30 09:45")
		r.lease("qa", "2026-11-30 09:43", "codex", started=True)
		r.tick("2026-11-30 10:03")
		self.assertEqual(0, r.creates())
		self.assertTrue(r.has_lease("qa"))

	def started(self, key: str, when: str, session: str = "chat-1") -> None:
		"""A started run in chat `session`, whose automation Orca no longer lists."""
		self.r.lease(key, when, "opus")
		lease.start(self.r.state, lease.Token(key, at(when)), session=session)

	def test_a_run_whose_turn_ended_but_wakes_again_keeps_its_lease(self):
		"""#118's builder on 2026-12-15: dispatched 16:15, its turn ended 16:26 with the gate in the background, Orca dropped
		its automation, it woke and committed at 16:35. No release and no second run at any tick of it."""
		r = self.r
		r.table("bs|Dinesh|Build|opus:opus|high|15,45 * * * *|10|pre-yes.sh|builder-sonnet|-")
		r.setslot("bs", "2026-12-15 16:15")
		self.started("bs", "2026-12-15 16:15")
		for now, idle in (("16:25", None), ("16:30", "16:26"), ("16:34", "16:26"), ("16:40", None), ("16:55", "16:43"), ("17:05", "16:43")):
			r.orca.idle_since = {("Dinesh", "chat-1"): at(f"2026-12-15 {idle}")} if idle else {}
			r.tick(f"2026-12-15 {now}")
		self.assertIn(("chat", "Dinesh", "chat-1"), r.orca.events)
		self.assertEqual(([], 0), (r.runs("lease-ended"), r.creates()))
		self.assertTrue(r.has_lease("bs"))

	def test_a_review_still_working_after_an_hour_keeps_its_lease(self):
		"""A review writes nothing in its workspace until its verdict; its chat is the only sign of life."""
		r = self.r
		r.table(REVIEW)
		self.started("rv", "2026-11-30 09:00")
		r.tick("2026-11-30 10:03")
		self.assertIn(("chat", "Gilfoyle", "chat-1"), r.orca.events)
		self.assertEqual(([], 0), (r.runs("lease-ended"), r.creates()))
		self.assertTrue(r.has_lease("rv"))

	def test_a_run_whose_chat_is_over_and_quiet_for_45_minutes_has_ended(self):
		"""#56: kept at minute 45 of the quiet, released and dispatched again after it"""
		r = self.r
		self.started("qa", "2026-11-30 09:00")
		r.orca.idle_since = {("Big Head", "chat-1"): at("2026-11-30 09:17")}
		r.tick("2026-11-30 10:02")
		self.assertTrue(r.has_lease("qa"))
		r.tick("2026-11-30 10:03")
		self.assertEqual((1, 1), (len(r.runs("lease-ended")), r.creates()))

	def test_a_run_waiting_on_an_unanswered_question_keeps_its_lease(self):
		"""#151: Orca gives such a chat no turn state, and shows it waiting where it is open"""
		r = self.r
		self.started("qa", "2026-11-30 09:00")
		r.orca.chat_idle_since = orca_saying(None, ["waiting"], active=at("2026-11-30 09:01") * 1000).chat_idle_since
		r.tick("2026-11-30 10:03")
		self.assertEqual((True, [], 0), (r.has_lease("qa"), r.runs("lease-ended"), r.creates()))

	def test_a_run_whose_chat_has_no_state_and_is_open_nowhere_is_released_after_45_quiet_minutes(self):
		"""#151, #56"""
		r = self.r
		self.started("qa", "2026-11-30 09:00")
		r.orca.chat_idle_since = orca_saying(None, [], active=at("2026-11-30 09:17") * 1000).chat_idle_since
		r.tick("2026-11-30 10:02")
		self.assertTrue(r.has_lease("qa"))
		r.tick("2026-11-30 10:03")
		self.assertEqual((1, 1), (len(r.runs("lease-ended")), r.creates()))

	def test_a_started_lease_without_a_session_waits_for_its_ttl(self):
		r = self.r
		self.started("qa", "2026-11-30 09:00", session="")
		r.orca.idle_since = {("Big Head", ""): at("2026-11-30 09:01")}
		r.tick("2026-11-30 10:03")
		self.assertTrue(r.has_lease("qa"))

	def test_unstarted_and_unlisted_is_released_after_15_minutes(self):
		"""unstarted minute 16: lease released | unstarted: dispatched again | unstarted: automation no longer listed is not removed"""
		r = self.r
		r.setslot("qa", "2026-11-30 09:45")
		r.lease("qa", "2026-11-30 09:47", "codex")
		r.tick("2026-11-30 10:03")
		self.assertEqual(1, len(r.runs("lease-unstarted")))
		self.assertEqual(1, r.creates())
		self.assertEqual([], r.orca.removed)

	def test_unstarted_and_never_fired_is_removed(self):
		"""unstarted still listed: removed"""
		r = self.r
		r.setslot("qa", "2026-11-30 09:45")
		r.lease("qa", "2026-11-30 09:47", "codex")
		r.orca.listing = {"result": {"automations": [{"id": "auto-old"}]}}
		r.tick("2026-11-30 10:03")
		self.assertEqual(["auto-old"], r.orca.removed)

	def test_fired_but_not_started_is_kept_until_the_ttl(self):
		"""fired not started: not removed | fired not started: no dispatch | fired not started: lease kept |
		fired not started: no lease-unstarted"""
		r = self.r
		r.setslot("qa", "2026-11-30 09:45")
		r.lease("qa", "2026-11-30 09:43", "codex")
		r.orca.listing = {"result": {"automations": [{"id": "auto-old", "lastRunAt": "2026-11-30T02:43:05Z"}]}}
		r.tick("2026-11-30 10:03")
		self.assertEqual([], r.orca.removed)
		self.assertEqual(0, r.creates())
		self.assertTrue(r.has_lease("qa"))
		self.assertEqual([], r.runs("lease-unstarted"))

	def test_run_skipped_by_orca_is_released_at_once(self):
		"""skipped minute 6: lease-skipped release | skipped: run removed | skipped: lease gone, reason logged |
		skipped: the old slot is not dispatched again at once"""
		r = self.r
		r.setslot("qa", "2026-11-30 10:00")
		r.lease("qa", "2026-11-30 09:57", "codex")
		r.orca.listing = {"result": {"automations": [{"id": "auto-old", "lastRunAt": "2026-11-30T02:58:05Z"}]}}
		r.orca.runs["auto-old"] = ("skipped_unavailable", "botPaused")
		r.tick("2026-11-30 10:03")
		self.assertEqual((1, 0), (len(r.runs("lease-skipped")), len(r.runs("lease-unstarted"))))
		self.assertEqual(["auto-old"], r.orca.removed)
		self.assertFalse(r.has_lease("qa"))
		self.assertEqual("codex auto-old (skipped_unavailable botPaused)", r.runs("lease-skipped")[0]["note"])
		self.assertEqual(0, r.creates())

	def test_run_that_failed_to_dispatch_is_released_too(self):
		r = self.r
		r.setslot("qa", "2026-11-30 10:00")
		r.lease("qa", "2026-11-30 09:57", "codex")
		r.orca.listing = {"result": {"automations": [{"id": "auto-old", "lastRunAt": "2026-11-30T02:58:05Z"}]}}
		r.orca.runs["auto-old"] = ("dispatch_failed", "")
		r.tick("2026-11-30 10:03")
		self.assertEqual(1, len(r.runs("lease-skipped")))

	def test_really_running_is_kept(self):
		"""running minute 6: lease kept"""
		r = self.r
		r.setslot("qa", "2026-11-30 10:00")
		r.lease("qa", "2026-11-30 09:57", "codex")
		r.orca.listing = {"result": {"automations": [{"id": "auto-old", "lastRunAt": "2026-11-30T02:58:05Z"}]}}
		r.orca.runs["auto-old"] = ("running", "")
		r.tick("2026-11-30 10:03")
		self.assertTrue(r.has_lease("qa"))
		self.assertEqual([], r.runs("lease-skipped"))

	def test_unreadable_list_releases_nothing(self):
		"""list error: no release, no dispatch"""
		r = self.r
		r.setslot("qa", "2026-11-30 09:45")
		r.lease("qa", "2026-11-30 09:47", "codex")
		r.orca.listing = None
		r.tick("2026-11-30 10:03")
		self.assertEqual((0, 0), (len(r.runs("lease-unstarted")), r.creates()))
		self.assertTrue(r.has_lease("qa"))

	def test_list_is_read_once_for_all_leases(self):
		r = self.r
		r.table(QA, "b|Dinesh|B|opus:opus|high|*/10 * * * *|10|pre-yes.sh|builder-opus|-")
		r.lease("qa", "2026-11-30 09:47", "codex")
		r.lease("b", "2026-11-30 09:47", "opus")
		r.tick("2026-11-30 10:03")
		self.assertEqual(1, [e[0] for e in r.orca.events].count("list"))

	def test_lease_past_its_ttl(self):
		"""past TTL: released | past TTL: dispatched (QA: 2 hours)"""
		r = self.r
		r.setslot("qa", "2026-11-30 09:45")
		r.lease("qa", "2026-11-30 07:50", "codex", started=True)
		r.tick("2026-11-30 10:03")
		self.assertEqual(1, len(r.runs("lease-ttl")))
		self.assertEqual(1, r.creates())

	def test_ttl_default_is_an_hour(self):
		r = self.r
		r.table("x|Laurie|X|sonnet:sonnet|low|*/10 * * * *|10|pre-yes.sh|shipper|-")
		r.setslot("x", "2026-11-30 09:50")
		r.lease("x", "2026-11-30 08:55", "sonnet", started=True)
		r.tick("2026-11-30 10:01")
		self.assertEqual(1, len(r.runs("lease-ttl")))

	def test_broken_lease_is_released(self):
		r = self.r
		r.setslot("qa", "2026-11-30 10:00")
		(r.N / "qa.lease").write_text("not json", encoding="utf-8")
		r.tick("2026-11-30 10:03")
		self.assertFalse(r.has_lease("qa"))
		self.assertIn("lease qa broken, released", r.error_log())

	def test_a_lease_that_cannot_be_read_is_kept(self):
		"""Another process refuses the file for the whole tick (#212): its run may be alive, so no second one starts."""
		r = self.r
		r.setslot("qa", "2026-11-30 09:45")
		r.lease("qa", "2026-11-30 09:50", "codex", started=True)
		with r.refused("read_text", "qa.lease"):
			r.tick("2026-11-30 10:03")
		self.assertTrue(r.has_lease("qa"))
		self.assertEqual(0, r.creates())
		self.assertRegex(r.error_log(), "lease qa could not be read, kept: .*in use")

	def test_a_lease_that_cannot_be_deleted_is_logged_and_the_next_station_still_runs(self):
		"""Past its TTL | broken | a script station's run that died: the lease stays, and is not logged as released."""
		def ttl(r):
			r.lease("qa", "2026-11-30 07:50", "codex", started=True)

		def broken(r):
			(r.N / "qa.lease").write_text("not json", encoding="utf-8")

		def died(r):
			r.lease("qa", "2026-11-30 09:50", stations.SCRIPT)

		for make in (ttl, broken, died):
			with self.subTest(make.__name__):
				r = self.r
				r.reset()
				r.table(QA, REVIEW)
				r.setslot("qa", "2026-11-30 09:45")
				make(r)
				with r.refused("unlink", "qa.lease"):
					self.assertEqual(1, r.tick("2026-11-30 10:03"))
				self.assertTrue(r.has_lease("qa"))
				self.assertEqual(["rv"], [x["ref"] for x in r.runs()])
				self.assertRegex(r.error_log(), "qa.lease could not be deleted: .*in use")
				self.assertNotIn("released", r.error_log())

	def test_a_state_file_that_cannot_be_deleted_does_not_stop_the_tick(self):
		for name, text in (("qa.wait", "1\n"), ("fetch-told", ""), ("stations-told", "old\n"),
				("outage", '{"since": 0, "fails": 1, "told": "", "flag": false}')):
			with self.subTest(name):
				r = self.r
				r.reset()
				r.table(QA, REVIEW)
				(r.N / name).write_text(text, encoding="utf-8")
				with r.refused("unlink", name):
					self.assertEqual(1, r.tick("2026-11-30 10:03"))
				self.assertEqual(2, r.creates())
				self.assertRegex(r.error_log(), f"{name} could not be deleted: .*in use")

	def test_a_settings_mark_that_cannot_be_deleted_does_not_stop_the_tick(self):
		with self.r.refused("unlink", "settings-told"):
			tick.settings_read(self.r.repo.ctx())
		self.assertRegex((self.r.repo.ctx().logs / "errors.log").read_text(encoding="utf-8"), "settings-told could not be deleted: .*in use")

	def test_model_out_of_limit_hands_over_to_the_next(self):
		"""model out of limit: released | model out of limit: opus takes it"""
		r = self.r
		r.setslot("qa", "2026-11-30 09:45")
		r.lease("qa", "2026-11-30 09:50", "codex", started=True)
		r.codex = True
		r.tick("2026-11-30 10:03")
		self.assertEqual(1, len(r.runs("lease-limited")))
		self.assertEqual("opus", r.created(1)["model"])

	def test_old_run_calling_done_does_not_free_the_new_runs_lease_ttl(self):
		"""TTL: release run A, dispatch B | A calls done: B's lease stays | TTL: no third run"""
		r = self.r
		r.setslot("qa", "2026-11-30 09:45")
		r.tick("2026-11-30 10:00")
		lease.start(r.state, lease.Token("qa", at("2026-11-30 10:00")))
		r.ticks("2026-11-30 10:15", "2026-11-30 12:00", minutes=15)
		r.tick("2026-11-30 12:05")
		self.assertEqual((1, 2), (len(r.runs("lease-ttl")), r.creates()))
		self.assertFalse(lease.done(r.state, lease.Token("qa", at("2026-11-30 10:00"))))
		self.assertEqual(at("2026-11-30 12:05"), lease.read(r.state, "qa")["at"])
		r.tick("2026-11-30 12:15")
		self.assertEqual(2, r.creates())

	def test_old_run_calling_done_does_not_free_the_new_runs_lease_limit(self):
		"""limit: release A, dispatch B on codex | limit: A calls done, no third run"""
		r = self.r
		r.table(REVIEW)
		r.setslot("rv", "2026-11-30 09:50")
		r.tick("2026-11-30 10:00")
		lease.start(r.state, lease.Token("rv", at("2026-11-30 10:00")))
		r.fable = True
		r.tick("2026-11-30 10:05")
		r.tick("2026-11-30 10:10")
		self.assertEqual((1, 2, "codex"), (len(r.runs("lease-limited")), r.creates(), r.created(2)["agent"]))
		self.assertFalse(lease.done(r.state, lease.Token("rv", at("2026-11-30 10:00"))))
		r.tick("2026-11-30 10:20")
		self.assertEqual(2, r.creates())


class ComputerOffTest(TickCase):
	"""#228: the computer is off from 09:20 to 10:00 the next day."""

	def setUp(self):
		super().setUp()
		self.r.table(QA)
		self.r.orca.listing = {"result": {"automations": [{"id": "auto-old"}]}}

	def off(self, started: bool = True) -> None:
		r = self.r
		r.lease("qa", "2026-11-30 09:10", "codex")
		if started:
			lease.start(r.state, lease.Token("qa", at("2026-11-30 09:10")), session="chat-1")
			r.orca.idle_since = {("Big Head", "chat-1"): at("2026-11-30 09:20")}
		r.ticks("2026-11-30 09:10", "2026-11-30 09:20")

	def assert_kept(self) -> None:
		self.assertEqual((True, 0, []), (self.r.has_lease("qa"), self.r.creates(), self.r.runs()))

	def test_a_run_that_comes_back_between_the_first_and_the_second_tick_keeps_its_lease(self):
		r = self.r
		self.off()
		r.tick("2026-12-01 10:00")
		self.assert_kept()
		r.orca.idle_since = {}
		r.ticks("2026-12-01 10:05", "2026-12-01 12:00")
		self.assert_kept()

	def test_a_run_that_stays_away_with_its_chat_over_is_released_45_minutes_after_the_return(self):
		r = self.r
		self.off()
		r.ticks("2026-12-01 10:00", "2026-12-01 10:45")
		self.assert_kept()
		r.tick("2026-12-01 10:50")
		self.assertEqual((1, 1), (len(r.runs("lease-ended")), r.creates()))

	def test_a_run_that_stays_away_without_an_answer_is_released_at_its_limit_from_the_return(self):
		r = self.r
		self.off()
		r.orca.idle_since = {}
		r.ticks("2026-12-01 10:00", "2026-12-01 12:00")
		self.assert_kept()
		r.tick("2026-12-01 12:01")
		self.assertEqual((1, 1), (len(r.runs("lease-ttl")), r.creates()))

	def test_a_run_not_started_yet_gets_its_15_minutes_again(self):
		r = self.r
		self.off(started=False)
		r.ticks("2026-12-01 10:00", "2026-12-01 10:15")
		self.assert_kept()
		r.tick("2026-12-01 10:16")
		self.assertEqual((1, 1), (len(r.runs("lease-unstarted")), r.creates()))

	def test_a_run_orca_skipped_is_released_5_minutes_after_the_return(self):
		r = self.r
		r.orca.listing = {"result": {"automations": [{"id": "auto-old", "lastRunAt": "2026-11-30T02:11:00Z"}]}}
		self.off(started=False)
		r.orca.runs["auto-old"] = ("skipped_unavailable", "botPaused")
		r.ticks("2026-12-01 10:00", "2026-12-01 10:05")
		self.assert_kept()
		r.tick("2026-12-01 10:06")
		self.assertEqual(1, len(r.runs("lease-skipped")))

	def test_a_pause_of_a_day_is_not_the_computer_being_off(self):
		r = self.r
		self.off()
		(r.N / "paused").touch()
		r.ticks("2026-11-30 09:25", "2026-12-01 09:55", minutes=15)
		(r.N / "paused").unlink()
		r.tick("2026-12-01 10:00")
		self.assertEqual(1, len(r.runs("lease-ttl")))

	def test_a_tick_that_cannot_read_the_station_table_still_beats(self):
		r = self.r
		self.off()
		for now in range(at("2026-11-30 09:35"), at("2026-11-30 12:00"), 900):
			r.tick("2026-11-30 09:35", now=now, table=r.repo.tmp / "missing.tsv")
		r.tick("2026-11-30 12:00")
		self.assertEqual(1, len(r.runs("lease-ttl")))

	def test_a_heartbeat_that_cannot_be_written_is_logged_and_the_tick_goes_on(self):
		r = self.r
		(r.N / "awake").mkdir()
		self.assertEqual(1, r.tick("2026-11-30 10:03"))
		self.assertEqual(1, r.creates())
		self.assertIn("awake", r.error_log())

	def test_seed_does_not_beat(self):
		self.r.tick("2026-11-30 10:03", seed=True)
		self.assertFalse((self.r.N / "awake").exists())


class QueueTest(TickCase):
	def test_stations_waiting_for_the_machine_go_first(self):
		"""K8 two ticks: 2 runs | K8 tick 1 dispatches a | K8 tick 2 dispatches b | K8 waiting stations before new ones: c, d, then a |
		K8 no station loses its slot"""
		r = self.r
		r.table("a|Dinesh|A|opus:opus|high|*/10 * * * *|10|pre-yes.sh|builder-opus|-",
			"b|Dinesh|B|sonnet:sonnet|medium|*/10 * * * *|10|pre-yes.sh|builder-sonnet|-",
			"c|Big Head|C|opus:opus|high|*/15 * * * *|10|pre-yes.sh|qa|-",
			"d|Gilfoyle|D|opus:opus|high|*/10 * * * *|10|pre-yes.sh|reviewer|-")
		for k in "abcd":
			r.setslot(k, "2026-11-30 09:30")
		for t in ("10:00", "10:05"):
			r.machine_slots = 1
			r.tick(f"2026-11-30 {t}")
		self.assertEqual(2, r.creates())
		self.assertIn(f"{r.P} · A · ", r.created(1)["name"])
		self.assertIn(f"{r.P} · B · ", r.created(2)["name"])
		(r.N / "a.lease").unlink()  # a is done; its 10:10 slot is due, but c and d have waited since 10:00
		for t in ("10:10", "10:15", "10:20"):
			r.machine_slots = 1
			r.tick(f"2026-11-30 {t}")
		self.assertEqual(["C", "D", "A"], [re.search(r" · (\w) · ", r.created(i)["name"]).group(1) for i in (3, 4, 5)])
		self.assertEqual(5, r.creates())

	def test_longest_wait_goes_first(self):
		r = self.r
		r.table("a|Dinesh|A|opus:opus|high|*/10 * * * *|10|pre-yes.sh|builder-opus|-",
			"b|Dinesh|B|opus:opus|high|*/10 * * * *|10|pre-yes.sh|builder-sonnet|-")
		r.setslot("a", "2026-11-30 09:50")
		r.setslot("b", "2026-11-30 09:50")
		(r.N / "b.wait").write_text(f"{at('2026-11-30 09:55')}\n")
		r.machine_slots = 1
		r.tick("2026-11-30 10:01")
		self.assertIn(f"{r.P} · B · ", r.created(1)["name"])  # b waited, a did not, though a is first in the table
		self.assertTrue((r.N / "a.wait").is_file())
		self.assertFalse((r.N / "b.wait").is_file())

	def test_no_machine_slot_leaves_the_slot_unrecorded(self):
		r = self.r
		r.table(QA)
		r.setslot("qa", "2026-11-30 09:45")
		r.machine_slots = 0
		self.assertEqual(1, r.tick("2026-11-30 10:03"))
		self.assertEqual((0, at("2026-11-30 09:45")), (r.creates(), r.slot("qa")))
		self.assertEqual(at("2026-11-30 10:03"), int((r.N / "qa.wait").read_text()))

	def test_budget_stops_dispatching_but_the_tick_finishes(self):
		r = self.r
		r.table(QA)
		r.setslot("qa", "2026-11-30 09:45")
		clock = iter([0.0, 100.0, 100.0, 100.0])
		self.assertEqual(1, r.tick("2026-11-30 10:03", monotonic=lambda: next(clock), budget=90))
		self.assertEqual(0, r.creates())
		self.assertEqual(at("2026-11-30 10:03"), int((r.N / "last").read_text()))
		r.tick("2026-11-30 10:08")  # the next tick has its own budget
		self.assertEqual(1, r.creates())


class CreateFailsTest(TickCase):
	def test_failed_create_changes_nothing_else(self):
		"""create fails: tick exits 1 | create fails: .slot unchanged | create fails: later station still considered |
		create fails: error.log gets stderr | create fails: every error.log line has a time |
		create fails: the next tick dispatches again"""
		r = self.r
		r.table("a|Dinesh|A|opus:opus|high|*/10 * * * *|10|pre-yes.sh|builder-opus|-",
			"b|Dinesh|B|opus:opus|high|*/10 * * * *|10|pre-no.sh|builder-sonnet|-")
		r.setslot("a", "2026-11-30 09:50")
		r.setslot("b", "2026-11-30 09:50")
		r.orca.fail_create = True
		self.assertEqual(1, r.tick("2026-11-30 10:01"))
		self.assertEqual(at("2026-11-30 09:50"), r.slot("a"))
		self.assertEqual(at("2026-11-30 10:00"), r.slot("b"))
		self.assertIn("station a: automations create returned no id: fake error", r.error_log())
		for line in r.error_log().splitlines():
			self.assertRegex(line, r"^\d{4}-\d\d-\d\dT", line)
		r.orca.fail_create = False
		r.tick("2026-11-30 10:06")
		self.assertEqual(2, r.creates())


class CreateTimesOutTest(unittest.TestCase):
	"""#167: Orca made the run although its create gave no id, so the next tick dispatches the station again."""

	def test_only_the_run_that_holds_the_lease_works(self):
		r = Rig()
		self.addCleanup(r.close)
		r.repo.publish()
		r.repo.append_config(f'FACTORY_MAIN_CHECKOUT="{r.repo.root.as_posix()}"\n')
		r.table(QA)
		r.setslot("qa", "2026-11-30 09:45")
		r.orca.fail_create = True
		r.tick("2026-11-30 10:01")
		r.orca.fail_create = False
		r.tick("2026-11-30 10:06")
		first, second = (re.search(r"Lease: (\S+:\d+)", c["prompt"])[1] for c in r.orca.created)

		def start(token: str) -> Path:
			return workspace.start(r.repo.ctx(), "qa", token, out=io.StringIO(), err=io.StringIO(), orca=r.orca)
		with self.assertRaises(Die):
			start(first)
		self.assertEqual([], r.orca.worktrees)
		self.assertTrue(start(second).is_dir())
		self.assertIn("started", lease.read(r.state, "qa"))

	def test_a_run_starts_only_after_its_create_has_answered_or_timed_out(self):
		self.assertGreater(tick.START_DELAY, orca.CALL_TIMEOUT)


class HasMedicTest(TickCase):
	"""has-medic (the Medic's precheck, a command of the dev line) reads error.log, so its lines must start with the time the tick wrote."""

	def medic(self) -> int:
		try:
			from line import has_medic
		except ImportError:
			self.skipTest("has-medic is part of a line, not the engine")
		return has_medic.run(self.r.repo.ctx(), [])

	def test_error_log_against_medic_last(self):
		"""has-medic: medic-last newer than the error -> exits 1 | has-medic: a line without a time does not count |
		has-medic: error newer than medic-last -> exits 0"""
		r = self.r
		r.table("a|Dinesh|A|opus:opus|high|*/10 * * * *|10|pre-yes.sh|builder-opus|-")
		r.setslot("a", "2026-11-30 09:50")
		r.orca.fail_create = True
		r.tick("2026-11-30 10:01")
		(r.state / "medic-last").write_text("2999-01-01T00:00:00Z\n")
		self.assertEqual(1, self.medic())
		with open(r.N / "error.log", "a", encoding="utf-8") as f:
			f.write("Error: stray line without a time\n")
		self.assertEqual(1, self.medic())
		(r.state / "medic-last").unlink()
		self.assertEqual(0, self.medic())


class AlarmTest(TickCase):
	def test_a_failing_tick_alarms_once_an_hour(self):
		"""error in 3 ticks: one alarm | error written to error.log"""
		r = self.r
		r.table("a|Dinesh|A|opus:opus|high|*/10 * * * *|10|pre-yes.sh|builder-opus|-")
		missing = r.repo.tmp / "khong-co.tsv"
		self.assertEqual([0, 1, 1], [r.tick(f"2026-11-30 {t}", table=missing) for t in ("10:00", "10:05", "10:10")])
		self.assertIn("factory tick failed midway", r.error_log())
		self.assertIn("FileNotFoundError", r.error_log())
		self.assertEqual(at("2026-11-30 10:00"), int((r.N / "alarm-last").read_text()))

	def test_unfinished_previous_tick_alarms(self):
		"""previous tick unfinished: alarm"""
		r = self.r
		(r.N / "begin").write_text(f"{at('2026-11-30 09:55')}\n")
		(r.N / "last").write_text(f"{at('2026-11-30 09:50')}\n")
		self.assertEqual(0, r.tick("2026-11-30 10:00"))
		self.assertIn("tick at 30/11 09:55 did not finish", r.error_log())

	def test_first_tick_is_no_alarm(self):
		"""first tick (no begin yet): no alarm"""
		self.assertEqual(1, self.r.tick("2026-11-30 10:00"))

	def test_a_limit_check_that_fails_leaves_its_reason_and_the_model_counts_as_usable(self):
		def broken():
			raise PermissionError("session.jsonl")
		r = self.r
		r.table("a|Dinesh|A|codex:codex|high|*/10 * * * *|10|pre-yes.sh|builder-opus|-")
		r.setslot("a", "2026-11-30 09:50")
		r.tick("2026-11-30 10:01", codex_limited=broken)
		self.assertEqual(1, r.creates())
		self.assertIn("could not check the limit of codex, taken as usable: PermissionError: session.jsonl",
			(r.ctx.logs / "errors.log").read_text(encoding="utf-8"))
		self.assertEqual("", r.error_log())  # a line there would start the Medic

	def test_station_that_crashes_alarms_and_the_next_one_still_runs(self):
		r = self.r
		r.table("a|Dinesh|A|opus:opus|high|*/10 * * * *|10|boom.sh|builder-opus|-",
			"b|Dinesh|B|opus:opus|high|*/10 * * * *|10|pre-yes.sh|builder-sonnet|-")

		def precheck(words):
			if words[0] == "boom.sh":
				raise RuntimeError("bash is gone")
			return ""
		self.assertEqual(0, r.tick("2026-11-30 10:01", precheck=precheck))
		self.assertEqual(1, r.creates())
		self.assertIn("station a: error RuntimeError: bash is gone", r.error_log())
		self.assertIn("alarm: station a failed (code 2)", r.error_log())

	def test_time_zone_that_cannot_load_names_the_fix(self):
		r = self.r
		r.table(QA)
		t = tick.Tick(r.ctx, r.deps("2026-11-30 10:00"))
		t.tzname = "Nowhere/Land"
		self.assertEqual(0, t.run())
		self.assertIn("py -3 -m pip install tzdata", r.error_log())
		self.assertEqual(0, r.creates())

	def test_a_tick_that_holds_the_lock_stops_the_next(self):
		"""One tick at a time: not held -> exit 1, nothing touched"""
		r = self.r
		r.table(QA)
		r.setslot("qa", "2026-11-30 09:45")
		with host.lock(r.N / "tick.lock") as held:
			self.assertTrue(held)
			self.assertEqual(1, r.tick("2026-11-30 10:03"))
			self.assertEqual(0, r.creates())
			self.assertFalse((r.N / "begin").exists())
		self.assertEqual(1, r.tick("2026-11-30 10:03"))
		self.assertEqual(1, r.creates())

	def test_paused_dispatches_nothing(self):
		"""paused: no dispatch, exits 1"""
		r = self.r
		r.table(QA)
		(r.N / "paused").touch()
		self.assertEqual(1, r.tick("2026-11-30 10:01"))
		self.assertEqual(0, r.creates())

	def test_paused_over_24_hours_alarms_once(self):
		"""paused over 24 hours: one alarm"""
		r = self.r
		(r.N / "paused").touch()
		old = at("2026-11-28 00:00")
		os.utime(r.N / "paused", (old, old))
		self.assertEqual(0, r.tick("2026-11-30 10:01"))
		self.assertEqual(1, r.tick("2026-11-30 10:06"))

	def test_environment_still_sets_the_clock_table_and_orca(self):
		"""TICK_NOW, FACTORY_STATIONS, ORCA, SLOT and TICK_BUDGET are honored"""
		r = self.r
		d = tick.real_deps(r.ctx, cli.main, {"TICK_NOW": "1234", "FACTORY_STATIONS": "x.tsv", "ORCA": "my-orca", "SLOT": "my-slot", "TICK_BUDGET": "7"})
		self.assertEqual((1234, Path("x.tsv"), "my-orca", 7.0), (d.now, d.table, d.orca.exe, d.budget))
		self.assertTrue(d.machine_slot())  # no such slot.sh: nothing gates the machine
		self.assertEqual(r.ctx.factory_dir / "stations.tsv", tick.real_deps(r.ctx, cli.main, {}).table)
		entry = r.repo.add_entry(stations=HEADER + QA.replace("|", "\t") + "\n")
		self.addCleanup(shutil.rmtree, entry)
		self.assertEqual(entry / "stations.tsv", tick.real_deps(r.repo.ctx(), cli.main, {}).table)


	def test_a_factory_command_precheck_runs_in_this_process_and_prints_nothing(self):
		"""`factory <command>` in the precheck column: its exit code decides, its output is handed back (#155), not printed"""
		def main(argv):
			print("oldest PR: 7")
			return 0 if argv == ["next-pr", "qa"] else 1
		out = io.StringIO()
		with contextlib.redirect_stdout(out):
			self.assertEqual("oldest PR: 7\n", tick.run_precheck(self.r.ctx.factory_dir / "bin", ["factory", "next-pr", "qa"], main))
			self.assertIsNone(tick.run_precheck(self.r.ctx.factory_dir / "bin", ["factory", "next-pr", "review"], main))
		self.assertEqual("", out.getvalue())

	def test_factory_tick_runs_its_factory_prechecks_in_this_process_with_one_github_token(self):
		r, ran, asked, real = Rig(), [], [], subprocess.run
		self.addCleanup(r.close)
		r.repo.publish()  # the tick fetches the main branch before it starts anything
		r.table(*(f"{key}|Big Head|QA|opus:opus|high|*/15 * * * *|10|factory probe {key}|qa|-" for key in ("one", "two")))

		def probe(args):
			ran.append((*args, os.getpid(), github.default_token()))
			return 1

		def run(cmd, *args, **kw):
			if cmd[0] != "gh":
				return real(cmd, *args, **kw)
			asked.append(cmd)
			return subprocess.CompletedProcess(cmd, 0, "a-token\n", "")
		env = {"TICK_NOW": str(at("2026-11-30 10:03")), "FACTORY_STATIONS": str(r.table_path), "ORCA": "no-orca", "GH_TOKEN": "", "GITHUB_TOKEN": ""}
		with mock.patch.dict(os.environ, env), mock.patch.object(cli, "FACTORY_DIR", r.ctx.factory_dir), \
				mock.patch.dict(cli.COMMANDS, {"probe": probe}), mock.patch.object(github, "_gh_token", []), \
				mock.patch.object(subprocess, "run", run), mock.patch.object(limits, "fable_limited", return_value=(False, "")), \
				mock.patch.object(github.GitHubForge, "sign_in_error", return_value=None), \
				mock.patch.object(limits, "codex_limited", return_value=(False, "")):
			self.assertEqual(1, cli.main(["tick"]))
		self.assertEqual([("one", os.getpid(), "a-token"), ("two", os.getpid(), "a-token")], ran)
		self.assertEqual(1, len(asked))

	def test_a_script_precheck_hands_back_what_it_prints(self):
		with tempfile.TemporaryDirectory() as d:
			Path(d, "pre.sh").write_text('echo rework; exit "$1"\n', encoding="utf-8", newline="\n")
			self.assertEqual("rework\n", tick.run_precheck(Path(d), ["pre.sh", "0"], cli.main))
			self.assertIsNone(tick.run_precheck(Path(d), ["pre.sh", "1"], cli.main))


class ProgramValueTest(TickCase):
	"""#266: a `=` cell takes the program's value; a row whose key the program's table does not have starts nothing."""

	def test_a_command_the_program_renames_runs_under_its_new_name(self):
		r = self.r
		program = r.ctx.program_table
		shipped = program.read_bytes()
		self.addCleanup(program.write_bytes, shipped)
		r.table("s|Laurie|=|script:-|-|*/15 * * * *|=|=|=|=")
		started = []
		for when, command in (("2026-11-30 10:03", "ship"), ("2026-11-30 10:18", "ship-it")):
			program.write_text(HEADER + f"s\tx\tS\tscript:-\t-\t0 0 1 1 *\t10\t-\tshipper\t{command}\n", encoding="utf-8")
			r.tick(when, start_script=lambda tok, minutes, words: started.append(words))
			(r.N / "s.lease").unlink()
		self.assertEqual([["ship"], ["ship-it"]], started)

	def test_a_run_of_a_dropped_station_keeps_the_longest_lease_limit(self):
		r = self.r
		r.table("gone|Dinesh|=|opus:opus|high|0 0 1 1 *|=|=|=|=")
		r.lease("gone", "2026-11-30 10:00", "opus", started=True)
		r.tick("2026-11-30 13:55")
		self.assertTrue(r.has_lease("gone"))
		r.tick("2026-11-30 14:05")
		self.assertFalse(r.has_lease("gone"))

	def test_it_alarms_once_and_the_others_go_on(self):
		r = self.r
		r.table(QA, QA.replace("qa|", "gone|", 1).replace("|QA|", "|=|"))
		r.setslot("qa", "2026-11-30 09:45")
		self.assertEqual(0, r.tick("2026-11-30 10:03"))
		self.assertEqual((1, "Big Head"), (r.creates(), r.created(1)["bot"]))
		self.assertEqual(1, r.tick("2026-11-30 12:03"))
		self.assertEqual(1, r.error_log().count("station gone does not start"))
		r.table(QA)
		r.tick("2026-11-30 12:08")
		r.table(QA, QA.replace("qa|", "gone|", 1).replace("|QA|", "|=|"))
		self.assertEqual(0, r.tick("2026-11-30 14:03"))
		self.assertEqual(2, r.error_log().count("station gone does not start"))

	def test_it_waits_until_the_tick_may_alarm(self):
		r = self.r
		r.table(QA.replace("qa|", "gone|", 1).replace("|QA|", "|=|"))
		(r.N / "alarm-last").write_text(f"{at('2026-11-30 09:30')}\n")
		self.assertEqual((1, ""), (r.tick("2026-11-30 10:03"), r.error_log()))
		self.assertEqual(0, r.tick("2026-11-30 10:33"))


class SeedTest(TickCase):
	def test_seed_fills_only_missing_slots(self):
		"""--seed keeps an existing .slot | --seed records the latest slot | --seed dispatches nothing"""
		r = self.r
		r.table("a|Dinesh|A|opus:opus|high|*/10 * * * *|10|pre-yes.sh|builder-opus|-")
		r.setslot("a", "2026-11-30 09:00")
		self.assertEqual(0, r.tick("2026-11-30 10:03", seed=True))
		self.assertEqual(at("2026-11-30 09:00"), r.slot("a"))
		(r.N / "a.slot").unlink()
		r.tick("2026-11-30 10:03", seed=True)
		self.assertEqual(at("2026-11-30 10:00"), r.slot("a"))
		self.assertEqual(0, r.creates())
		self.assertFalse((r.N / "begin").exists())

	def test_setup_bots_seed_waits_for_a_running_tick_then_gives_up(self):
		r = self.r
		r.table(QA)
		real = host.lock
		with host.lock(r.N / "tick.lock"), mock.patch.object(host, "lock", lambda path, wait=0: real(path, 0.2)):  # the real wait is 30 s
			with self.assertRaises(tick.TickError):
				tick.Tick(r.ctx, r.deps("2026-11-30 10:03")).seed()


class RealTableTest(TickCase):
	"""The stations.tsv the line ships (the temp repo starts from it, not from the owner's edited copy)."""

	def setUp(self):
		super().setUp()
		self.real = self.r.repo.factory / "stations.tsv"
		if not self.real.is_file():
			self.skipTest("no stations.tsv: this is not an installed line")
		self.rows = [x for x in self.real.read_text(encoding="utf-8").splitlines() if x.strip() and not x.startswith("#")]

	def test_every_row_has_10_columns_and_a_valid_key(self):
		"""real table: every row has 10 columns | real table: valid keys"""
		self.assertEqual([], [x for x in self.rows if len(x.split("\t")) != 10])
		self.assertEqual([], [x for x in self.rows if not re.fullmatch(r"[a-z0-9-]+", x.split("\t")[0])])

	def test_every_precheck_is_a_script_in_bin_or_a_factory_command(self):
		"""real table: every precheck exists"""
		for row in self.rows:
			words = row.split("\t")[7].split()
			if words and words != ["-"]:
				found = cli._find(words[1]) if words[0] == "factory" and len(words) > 1 else (self.real.parent / "bin" / words[0]).is_file()
				self.assertTrue(found, row)

	def test_every_station_has_the_expected_latest_slot(self):
		"""real table: every station has a slot | real table: compass Monday 8:30 | real table: health Sunday 10:00 |
		real table: QA batch 10,15,20 | real table: Ship :25/:55 8-23"""
		r = self.r
		self.assertEqual(0, r.tick("2026-11-30 10:03", seed=True, table=self.real))
		self.assertEqual(len(self.rows), len(list(r.N.glob("*.slot"))))
		self.assertEqual(at("2026-11-30 08:30"), r.slot("compass"))
		self.assertEqual(at("2026-11-29 10:00"), r.slot("health"))
		self.assertEqual(at("2026-11-30 10:00"), r.slot("qa-batch"))
		self.assertEqual(at("2026-11-30 09:55"), r.slot("ship"))


class CronTest(unittest.TestCase):
	def test_day_of_month_or_day_of_week_when_both_given(self):
		"""cron: a day-of-month and a day-of-week together match either"""
		# 2026-11-30 is a Monday; "0 8 15 * 1" fires on the 15th and on Mondays
		self.assertEqual(at("2026-11-30 08:00"), stations.latest_slot("0 8 15 * 1", at("2026-11-30 12:00"), TZ))
		self.assertEqual(at("2026-11-30 08:00"), stations.latest_slot("0 8 * * 7,1", at("2026-11-30 12:00"), TZ))  # 7 is Sunday too
		self.assertEqual(at("2026-11-29 08:00"), stations.latest_slot("0 8 * * 7", at("2026-11-30 12:00"), TZ))
		self.assertIsNone(stations.latest_slot("0 8 30 2 *", at("2026-11-30 12:00"), TZ))  # no 30 February

	def test_steps_and_ranges(self):
		self.assertEqual(at("2026-11-30 09:55"), stations.latest_slot("25,55 8-23 * * *", at("2026-11-30 10:03"), TZ))
		self.assertEqual(at("2026-11-30 10:00"), stations.latest_slot("*/15 * * * *", at("2026-11-30 10:03"), TZ))
		self.assertEqual(at("2026-11-30 10:00"), stations.latest_slot("0 10,15,20 * * *", at("2026-11-30 12:03"), TZ))


# --- the precheck line of the Nhịp automation, as the shell Orca runs it ---

def run_shell(line: str, env: dict[str, str] | None = None) -> int:
	"""Run `line` the way Orca does: cmd.exe /d /s /c on Windows (the command line goes through untouched), sh elsewhere."""
	e = {**os.environ, **(env or {})}
	if host.WINDOWS:
		return subprocess.run(f'cmd.exe /d /s /c "{line}"', env=e, capture_output=True).returncode
	return subprocess.run(["sh", "-c", line], env=e, capture_output=True).returncode


class WrapperTest(unittest.TestCase):
	"""setup_bots.precheck_command: exit code 1 of the tick stays 1, and 0, 2, a crash or a missing launcher become 0."""

	def fake_launcher(self, d: Path) -> None:
		d.mkdir(parents=True)
		if host.WINDOWS:
			(d / "factory.cmd").write_bytes(b"@echo off\r\nexit /b %FAKE_RC%\r\n")
		else:
			(d / "factory").write_text("#!/bin/sh\nexit $FAKE_RC\n")
			(d / "factory").chmod(0o755)

	def codes(self, d: Path, rcs) -> list[int]:
		line = lambda p: setup_bots.precheck_command(str(p))
		return [run_shell(line(d), {"FAKE_RC": str(rc)}) for rc in rcs]

	@unittest.skipUnless(host.WINDOWS, "the cmd.exe line")
	def test_cmd_exe_line(self):
		"""wrapper: normal tick -> 1 | launcher missing -> 0, in cmd.exe, in a folder with a space in its name"""
		with TempRepo() as r:
			d = r.tmp / "bin dir"
			self.fake_launcher(d)
			self.assertEqual([0, 1, 0, 0, 0, 0], self.codes(d, (0, 1, 2, 255, -1, 9009)))
			self.assertEqual(0, run_shell(setup_bots.precheck_command(str(r.tmp / "no such dir"))))

	@unittest.skipIf(host.WINDOWS, "the sh line")
	def test_sh_line(self):
		"""wrapper: normal tick -> 1 | launcher missing -> 0"""
		with TempRepo() as r:
			d = r.tmp / "bin dir"
			self.fake_launcher(d)
			self.assertEqual([0, 1, 0, 0, 0], self.codes(d, (0, 1, 2, 255, 127)))
			self.assertEqual(0, run_shell(setup_bots.precheck_command(str(r.tmp / "no such dir"))))

	def test_real_launcher_through_the_shell(self):
		"""wrapper: normal tick -> 1 (the installed launcher, a real tick with nothing due) | a failing tick -> 0 |
		wrapper: launcher renamed -> 0 (the launcher is missing)"""
		with TempRepo() as r:
			table = r.tmp / "stations.tsv"
			table.write_text(HEADER, encoding="utf-8")
			r.install_code()
			line = setup_bots.precheck_command(str(r.factory / "bin"))
			env = {"TICK_NOW": str(at("2026-11-30 10:01")), "FACTORY_STATIONS": str(table)}
			self.assertEqual(1, run_shell(line, env))
			self.assertEqual(0, run_shell(line, {**env, "FACTORY_STATIONS": str(r.tmp / "khong-co.tsv")}))
			self.assertEqual(0, run_shell(setup_bots.precheck_command(str(r.factory / "khong-co"))))

	def test_a_failure_before_the_state_folder_alarms_at_most_once_an_hour(self):
		"""A tick outside a git repository has no state folder to keep its alarm hour in; it still alarms (0) once,
		then stays quiet (1) for an hour, so a broken install does not start a model run every 5 minutes."""
		with TempRepo() as r:
			(r.root / ".git").rename(r.root / "not-git")
			env = {**os.environ, "TEMP": str(r.tmp), "TMP": str(r.tmp), "TMPDIR": str(r.tmp)}
			codes = []
			for when in ("2026-11-30 10:00", "2026-11-30 10:05", "2026-11-30 10:59", "2026-11-30 11:00"):
				p = r.run_factory("tick", env={**env, "TICK_NOW": str(at(when))})
				self.assertIn(b"tick failed", p.stderr)
				codes.append(p.returncode)
			self.assertEqual([0, 1, 1, 0], codes)


class BrokenSettingsTest(unittest.TestCase):
	def setUp(self):
		self.r = TempRepo()
		self.addCleanup(self.r.close)
		self.entry = self.r.add_entry()
		self.N = self.r.ctx().state_dir / "nhip"
		(self.r.factory / "stations.tsv").write_text(HEADER, encoding="utf-8")

	def ticks(self, *when: str) -> list[int]:
		return [self.r.run_factory("tick", env={**os.environ, "TICK_NOW": str(at(w))}).returncode for w in when]

	def pc(self, text: str) -> None:
		(self.entry / "config.sh").write_text(text, encoding="utf-8")

	def errors(self) -> list[str]:
		f = self.N / "error.log"
		return f.read_text(encoding="utf-8").splitlines() if f.is_file() else []

	def test_one_alarm_and_one_line_per_reason_until_the_settings_can_be_read(self):
		self.pc('FACTORY_WIP_OPUS="two"\n')
		self.assertEqual([0, 1, 1], self.ticks("2026-11-30 10:00", "2026-11-30 10:05", "2026-11-30 12:00"))
		(line,) = self.errors()
		self.assertIn(f"{(self.entry / 'config.sh').as_posix()}:1: FACTORY_WIP_OPUS must be a number", line)
		self.assertFalse((self.N / "last").exists())
		self.pc('FACTORY_TZ="open\n')
		self.assertEqual([0, 1], self.ticks("2026-11-30 12:05", "2026-11-30 12:10"))
		self.assertEqual(2, len(self.errors()))
		self.pc("")
		self.assertEqual([1], self.ticks("2026-11-30 12:15"))
		self.pc('FACTORY_WIP_OPUS="two"\n')
		self.assertEqual([0], self.ticks("2026-11-30 12:20"))

	def test_broken_settings_are_not_taken_for_a_computer_that_was_off(self):
		self.ticks("2026-11-30 10:00")
		self.pc('FACTORY_WIP_OPUS="two"\n')
		self.ticks("2026-11-30 10:10", "2026-11-30 10:20")
		self.assertEqual(0, awake.back(self.N.parent, at("2026-11-30 10:20")))

	def test_a_missing_address_is_not_set_up_and_starts_nothing(self):
		(self.r.factory / "config.sh").write_text("", encoding="utf-8")
		self.assertEqual([0, 1], self.ticks("2026-11-30 10:00", "2026-11-30 10:05"))
		self.assertIn("not set up on this PC: no value for FACTORY_REPO, FACTORY_OWNER, FACTORY_BASE", self.errors()[0])


	def test_a_repair_merged_on_main_reaches_a_tick_that_stopped_at_the_broken_file(self):
		main = self.r.root / ".factory" / "config.sh"
		main.parent.mkdir()
		main.write_text("FACTORY_MAX_ROUNDS=two\n", encoding="utf-8")
		self.r.publish()
		self.assertEqual([0, 1], self.ticks("2026-11-30 10:00", "2026-11-30 10:05"))
		(line,) = self.errors()
		self.assertIn("origin/main .factory/config.sh:1: FACTORY_MAX_ROUNDS must be a number", line)
		main.write_text("FACTORY_MAX_ROUNDS=2\n", encoding="utf-8")
		self.r.git("add", ".factory")
		self.r.git("commit", "-qm", "repair")
		self.r.git("push", "-q", "origin", "main")
		self.r.git("update-ref", "refs/remotes/origin/main", "main~1")  # merged on GitHub: only a fetch brings it
		self.assertEqual([1], self.ticks("2026-11-30 10:10"))
		self.assertEqual((1, True), (len(self.errors()), (self.N / "last").exists()))


class OfflineTest(TickCase):
	"""The main branch cannot be fetched: nothing starts, the slot stays, one alarm after 30 minutes (#265)."""
	EVERY_HOUR = "a|Dinesh|A|opus:opus|high|0 * * * *|55|pre-yes.sh|builder-opus|-"

	def setUp(self):
		super().setUp()
		self.r.table(self.EVERY_HOUR)
		self.r.setslot("a", "2026-11-30 09:00")
		self.fetches = 0

	def offline(self):
		self.fetches += 1
		raise CannotFetch("could not fetch origin/main")

	def ticks(self, *times: str, refresh=None) -> list[int]:
		return [self.r.tick(f"2026-11-30 {t}", refresh=refresh or self.offline) for t in times]

	def test_the_slot_waits_and_the_owner_hears_once_after_30_minutes(self):
		r = self.r
		self.assertEqual([1] * 6, self.ticks("10:00", "10:05", "10:10", "10:15", "10:20", "10:25"))
		self.assertEqual("", r.error_log())
		self.assertEqual([0, 1, 1], self.ticks("10:30", "10:35", "10:40"))
		(line,) = r.error_log().splitlines()
		self.assertIn("alarm: nothing starts since 30/11 10:00: could not fetch origin/main", line)
		self.assertEqual((0, at("2026-11-30 09:00"), []), (r.creates(), r.slot("a"), r.prechecks))
		self.assertEqual([1], self.ticks("10:45", refresh=lambda: r.ctx))
		self.assertEqual((1, at("2026-11-30 10:00")), (r.creates(), r.slot("a")))

	def test_a_fetch_that_works_ends_the_row_of_failures(self):
		self.ticks("10:00")
		self.ticks("10:05", refresh=lambda: self.r.ctx)
		(self.r.N / "a.lease").unlink()
		self.assertEqual([1], self.ticks("11:00"))
		self.assertEqual("", self.r.error_log())

	def test_nothing_due_fetches_nothing(self):
		self.r.setslot("a", "2026-11-30 10:00")
		self.ticks("10:05")
		self.assertEqual(0, self.fetches)

	def test_one_fetch_serves_every_station_of_a_tick(self):
		self.r.table(self.EVERY_HOUR, self.EVERY_HOUR.replace("a|", "b|", 1))
		self.r.setslot("b", "2026-11-30 09:00")
		self.ticks("10:00")
		self.assertEqual(1, self.fetches)

	def test_broken_settings_just_fetched_start_nothing_and_are_told_once(self):
		def broken():
			raise ConfigError("the settings cannot be used: origin/main .factory/config.sh:1: bad")
		self.r.setslot("a", "2026-11-30 08:00")
		self.ticks("09:50")
		self.assertTrue((self.r.N / "fetch-failed").exists())
		self.r.setslot("a", "2026-11-30 09:00")
		self.assertEqual([0, 1], self.ticks("10:00", "10:05", refresh=broken))
		self.assertFalse((self.r.N / "fetch-failed").exists())
		self.assertEqual((0, at("2026-11-30 09:00"), 1), (self.r.creates(), self.r.slot("a"), len(self.r.error_log().splitlines())))


class EffortTest(TickCase):
	"""#155: the effort cell `medium,rework:high` picks the run's effort by the word its precheck prints."""
	BUILD = "b|Dinesh|Build|opus:opus|{}|*/10 * * * *|10|{}|builder-opus|-"

	def effort(self, cell: str, report: str, precheck: str = "pre-yes.sh opus") -> str:
		r = self.r
		r.reset()
		r.table(self.BUILD.format(cell, precheck))
		r.report = report
		r.tick("2026-11-30 10:01")
		self.assertEqual(1, r.creates())
		return r.created(1)["effort"]

	def test_rework_gets_the_rework_effort(self):
		self.assertEqual("high", self.effort("medium,rework:high", "rework\n"))

	def test_new_work_gets_the_first_value(self):
		self.assertEqual("medium", self.effort("medium,rework:high", "new\n"))

	def test_the_word_inside_a_longer_line_is_not_a_report(self):
		self.assertEqual("medium", self.effort("medium,rework:high", "#12 rework login\n"))

	def test_a_precheck_that_reports_nothing_gets_the_first_value(self):
		self.assertEqual("medium", self.effort("medium,rework:high", ""))
		self.assertEqual("medium", self.effort("medium,rework:high", "", precheck="-"))

	def test_a_plain_value_is_one_effort_for_every_run(self):
		self.assertEqual("high", self.effort("high", "rework\n"))
		self.assertEqual("high", self.effort("high", "new\n"))
		self.assertEqual("high", self.effort("high", ""))

	def test_the_dispatched_line_shows_the_effort_used(self):
		self.effort("medium,rework:high", "rework\n")
		self.assertEqual("opus opus auto-1 effort=high", self.r.runs("dispatched")[0]["note"])


if __name__ == "__main__":
	unittest.main()
