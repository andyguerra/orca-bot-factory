"""Script stations (chain `script:-`, #163): the tick starts a `factory` command in the background and moves on. The commands
here are real processes: `nap <seconds> <exit code>`, added to the temp install's own copy of cli.py."""
from __future__ import annotations

import re
import subprocess
import time
import unittest
from unittest import mock

from factory import host, lease, script_station
from test_tick import Rig, at

NAP = '''

def _nap(args):
	print("pid", os.getpid(), flush=True)
	print("stop at", os.environ.get("FACTORY_STOP_AT"), flush=True)
	print("napping", *args, "in", os.getcwd(), flush=True)
	time.sleep(float(args[0]))
	return int(args[1])


COMMANDS["nap"] = _nap
'''


class ScriptStationTest(unittest.TestCase):
	@classmethod
	def setUpClass(cls):
		cls.rig = Rig()
		cls.rig.repo.install_code()
		with open(cls.rig.repo.factory / "py" / "factory" / "cli.py", "a", encoding="utf-8", newline="\n") as f:
			f.write(NAP)

	@classmethod
	def tearDownClass(cls):
		cls.rig.close()

	def setUp(self):
		self.r = self.rig
		self.r.reset()
		self.started: list[subprocess.Popen] = []
		real = script_station.start
		patch = mock.patch.object(script_station, "start", lambda *a: self.started.append(real(*a)) or self.started[-1])
		patch.start()
		self.addCleanup(patch.stop)

	def tearDown(self):
		for p in self.started:
			host.kill_tree(p.pid)  # nothing once it has ended
			p.wait(30)

	def station(self, task: str, extra: str = "") -> None:
		self.r.table(*([extra] if extra else []), f"ship|Laurie|Ship|script:-|-|*/5 * * * *|10|pre-yes.sh|shipper|{task}")

	def finish(self) -> None:
		self.started[-1].wait(60)

	def until_napping(self) -> None:
		end = time.monotonic() + 30
		while "napping" not in self.output():
			self.assertLess(time.monotonic(), end, "the command did not start")
			time.sleep(0.1)

	def end_command(self, pid: int) -> None:
		"""Kill a command whose run is gone, and wait until it lets go of ship.log, which the next test's reset deletes."""
		host.kill_tree(pid)
		end = time.monotonic() + 30
		while (self.r.N / "ship.log").exists():
			self.assertLess(time.monotonic(), end, "the command did not end")
			try:
				(self.r.N / "ship.log").unlink()
			except PermissionError:
				time.sleep(0.1)

	def output(self) -> str:
		return (self.r.N / "ship.log").read_text(encoding="utf-8")

	def failure(self) -> str:
		(line,) = self.r.runs("failed")
		self.assertEqual("ship", line["ref"])
		self.assertEqual(0, self.medic())
		return line["note"]

	def medic(self) -> int:
		try:
			from line import has_medic
		except ImportError:
			self.skipTest("has-medic is part of a line, not the engine")
		return has_medic.run(self.r.ctx, [])

	def test_a_due_station_runs_its_command_and_the_tick_does_not_wait(self):
		r = self.r
		self.station("nap 5 0")
		begin = time.monotonic()
		self.assertEqual(1, r.tick("2026-11-30 10:01", machine_slot=lambda: False))  # needs no machine slot
		self.assertLess(time.monotonic() - begin, 5)
		self.assertIsNone(self.started[0].poll())
		self.assertEqual((0, True, at("2026-11-30 10:00")), (r.creates(), r.has_lease("ship"), r.slot("ship")))
		self.assertEqual(["script nap 5 0"], [x["note"] for x in r.runs("dispatched")])
		self.finish()
		self.assertIn("napping 5 0 in ", self.output())
		self.assertNotIn(str(r.repo.root), self.output())
		self.assertFalse(r.has_lease("ship"))
		self.assertEqual([], r.runs("failed"))
		self.assertEqual(1, self.medic())

	def test_a_slot_that_comes_while_it_runs_starts_nothing(self):
		r = self.r
		self.station("nap 60 0")
		r.tick("2026-11-30 10:01")
		self.until_napping()
		r.tick("2026-11-30 12:01")  # past the 60 minutes too: its own process keeps the time, not the tick
		self.assertEqual(str(at("2026-11-30 12:01")), (r.N / "last").read_text().strip())  # the tick ran through
		self.assertEqual((1, True, []), (len(self.started), r.has_lease("ship"), r.runs("failed")))

	def test_a_station_waiting_for_the_machine_does_not_hold_it_back(self):
		r = self.r
		self.station("nap 0 0", "a|Dinesh|A|opus:opus|high|*/5 * * * *|10|pre-yes.sh|builder-opus|-")
		r.machine_slots = 0
		r.tick("2026-11-30 10:01")
		self.assertEqual((0, 1), (r.creates(), len(self.started)))
		self.finish()

	def test_a_missing_command_wakes_the_medic(self):
		self.station("no-such-command")
		self.r.tick("2026-11-30 10:01")
		self.finish()
		self.assertEqual("could not start: no-such-command is not a factory command", self.failure())
		self.assertFalse(self.r.has_lease("ship"))

	def test_a_command_that_fails_wakes_the_medic_with_its_last_line(self):
		self.station("nap 0 3")
		self.r.tick("2026-11-30 10:01")
		self.finish()
		self.assertRegex(self.failure(), r"^factory nap 0 3 exited 3: napping 0 3 in ")
		self.assertFalse(self.r.has_lease("ship"))

	def test_the_time_limit_is_the_sections_lease_ttl(self):
		calls = []
		start = lambda tok, minutes, words: calls.append((str(tok), minutes, words))
		self.station("nap 0 0")
		self.r.tick("2026-11-30 10:01", start_script=start)
		self.r.table("gate|Laurie|G|script:-|-|*/5 * * * *|10|-|builder-x|nap 0 0")
		self.r.tick("2026-11-30 10:01", start_script=start)
		now = at("2026-11-30 10:01")
		self.assertEqual([(f"ship:{now}", 60, ["nap", "0", "0"]), (f"gate:{now}", 240, ["nap", "0", "0"])], calls)

	def test_the_command_is_told_when_it_will_be_stopped(self):
		tok = lease.Token("ship", at("2026-11-30 10:01"))
		lease.write(self.r.state, "ship", tok.at, tok.at, "", "script")
		before = int(time.time())
		script_station.start(self.r.ctx, tok, 7, ["nap", "0", "0"])
		self.finish()
		stop = int(re.search(r"^stop at (\d+)$", self.output(), re.M)[1])
		self.assertTrue(before + 7 * 60 <= stop <= time.time() + 7 * 60, stop - before)

	def test_a_command_past_its_limit_is_stopped_and_wakes_the_medic(self):
		tok = lease.Token("ship", at("2026-11-30 10:01"))
		lease.write(self.r.state, "ship", tok.at, tok.at, "", "script")
		begin = time.monotonic()
		script_station.start(self.r.ctx, tok, 0, ["nap", "60", "0"])
		self.finish()
		self.assertLess(time.monotonic() - begin, 50)
		self.assertEqual("factory nap 60 0 ran past its limit of 0 minutes and was stopped", self.failure())
		self.assertFalse(self.r.has_lease("ship"))

	def test_a_run_that_cannot_be_started_wakes_the_medic_once(self):
		def refuse(*_):
			raise FileNotFoundError("no python here")
		self.station("nap 0 0")
		self.r.tick("2026-11-30 10:01", start_script=refuse)
		self.r.tick("2026-11-30 10:04", start_script=refuse)
		self.assertEqual("could not start factory nap 0 0: no python here", self.failure())
		self.assertFalse(self.r.has_lease("ship"))

	def test_a_run_that_was_killed_is_noticed_by_the_next_tick(self):
		r = self.r
		self.station("nap 60 0")
		r.tick("2026-11-30 10:01")
		self.until_napping()
		self.addCleanup(self.end_command, int(re.search(r"^pid (\d+)$", self.output(), re.M)[1]))
		self.started[0].kill()  # the run alone: with its command dead too, it could still log that before it dies
		self.started[0].wait(30)
		r.tick("2026-11-30 10:04")
		self.assertIn("stopped before it finished", self.failure())
		self.assertFalse(r.has_lease("ship"))

	def test_a_run_that_is_still_starting_does_not_count_as_dead(self):
		self.station("nap 0 0")
		self.r.tick("2026-11-30 10:01", start_script=lambda *_: None)
		self.r.tick("2026-11-30 10:01", start_script=lambda *_: None)
		self.assertEqual((True, []), (self.r.has_lease("ship"), self.r.runs("failed")))

	def test_a_command_that_cannot_be_stopped_is_reported_not_waited_for(self):
		alive = []
		popen, kill = subprocess.Popen, host.kill_tree
		self.addCleanup(lambda: [(kill(p.pid), p.wait(30)) for p in alive])
		with mock.patch.object(subprocess, "Popen", lambda *a, **k: alive.append(popen(*a, **k)) or alive[-1]), \
				mock.patch.object(host, "kill_tree"), mock.patch.object(script_station, "KILL_WAIT", 0.1):
			why = script_station._supervise(self.r.ctx, "ship", 0, ["nap", "60", "0"])
		self.assertIsNone(alive[0].poll())
		self.assertEqual("factory nap 60 0 ran past its limit of 0 minutes and could not be stopped", why)

	def test_a_station_with_no_command_wakes_the_medic(self):
		self.station("-")
		self.r.tick("2026-11-30 10:01")
		self.finish()
		self.assertEqual("could not start: - is not a factory command", self.failure())

	def test_a_run_whose_lease_is_gone_runs_nothing(self):
		script_station.start(self.r.ctx, lease.Token("ship", 1), 1, ["nap", "0", "0"])
		self.finish()
		self.assertIn("ship:1 no longer holds its station, nothing run", self.output())
		self.assertNotIn("napping", self.output())


if __name__ == "__main__":
	unittest.main()
