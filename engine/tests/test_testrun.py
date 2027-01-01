"""testrun: what `factory test` runs, shows and leaves behind (#247)."""
from __future__ import annotations

import io
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from factory import host, testrun
from factory.cli import FACTORY_DIR

HEAD = "import io, os, subprocess, sys, time, unittest\nfrom pathlib import Path\nHERE = Path(__file__).parent\nclass T(unittest.TestCase):\n"
OK = "\tdef test_ok(self): pass\n"
WRONG = "\tdef test_wrong(self): self.assertEqual(1, 2)\n"
# A test that hangs with a process of its own; each of the two holds a lock file for as long as it lives.
HANG = f"""	def test_hang(self):
		from factory import host
		hold = ("import sys, time; from pathlib import Path; sys.path.insert(0, sys.argv[1]); from factory import host\\n"
			"with host.lock(Path(sys.argv[2])): print('held', flush=True); time.sleep(60)")
		with host.lock(HERE / "file.lock"):
			p = subprocess.Popen([sys.executable, "-c", hold, {str(FACTORY_DIR / "py")!r}, str(HERE / "child.lock")], stdout=subprocess.PIPE)
			p.stdout.readline()
			(HERE / "hanging").touch()
			time.sleep(60)
"""


class RunCase(unittest.TestCase):
	def setUp(self):
		tmp = tempfile.TemporaryDirectory()
		self.addCleanup(tmp.cleanup)
		self.dir = Path(tmp.name)

	def files(self, **bodies: str) -> None:
		for name, body in bodies.items():
			(self.dir / f"test_{name}.py").write_text(HEAD + body, encoding="utf-8")

	def run_tests(self, pattern: str = "test_*.py") -> tuple[int, list[str]]:
		out = io.StringIO()
		code = testrun.run(self.dir, pattern, out)
		self.assertTrue(out.getvalue().endswith("\n"), out.getvalue())
		return code, out.getvalue().splitlines()


class ReportTest(RunCase):
	def test_the_last_line_names_each_failure_and_error_of_every_file(self):
		self.files(a=OK + WRONG + "\tdef test_broken(self): raise RuntimeError('x')\n", b=OK, c=WRONG)
		code, lines = self.run_tests()
		self.assertEqual(1, code)
		self.assertEqual("factory test: 3 failed: test_a.T.test_wrong, test_a.T.test_broken, test_c.T.test_wrong", lines[-1])
		self.assertEqual(2, sum(line.endswith(" ... ok") for line in lines))
		self.assertEqual(["ERROR: test_broken", "FAIL: test_wrong", "FAIL: test_wrong"],
			[line.partition(" (")[0] for line in lines if line.startswith(("FAIL:", "ERROR:"))])

	def test_no_test_sees_the_owners_folder(self):
		self.files(a="\tdef test_home(self): self.assertFalse(Path(os.environ['FACTORY_HOME']).exists())\n")
		with mock.patch.dict(os.environ, {"FACTORY_HOME": str(self.dir)}):
			self.assertEqual(0, self.run_tests()[0])

	def test_the_last_line_stays_last_whatever_a_test_prints(self):
		self.files(a=WRONG + "\tdef test_prints(self): print('on stdout'); print('é, no newline', end='')\n")
		with mock.patch("sys.stdout", io.StringIO()) as stdout:
			code, lines = self.run_tests()
		self.assertEqual("", stdout.getvalue())
		self.assertEqual(1, code)
		self.assertIn("é, no newline", lines)
		self.assertEqual("factory test: 1 failed: test_a.T.test_wrong", lines[-1])

	def test_a_test_that_leaves_stdout_replaced_fails_its_file(self):
		self.files(a=OK, leak="\tdef test_ok(self): sys.stdout = io.StringIO()\n")
		code, lines = self.run_tests()
		self.assertEqual(1, code)
		self.assertEqual("factory test: 1 failed: test_leak.py: a test left sys.stdout replaced", lines[-1])

	def test_a_file_whose_process_ends_halfway_is_named_and_the_others_still_run(self):
		self.files(a=OK + "\tdef test_quits(self): os._exit(0)\n", b=OK)
		code, lines = self.run_tests()
		self.assertEqual(1, code)
		self.assertEqual("factory test: 1 failed: test_a.py: its process ended with exit code 0 before its tests did", lines[-1])
		self.assertIn("ERROR: test_a.py: its process ended with exit code 0 before its tests did", lines)
		self.assertEqual(["test_ok (test_a.T.test_ok) ... ok", "test_ok (test_b.T.test_ok) ... ok"],
			[line for line in lines if line.endswith(" ... ok")])

	def test_a_file_whose_process_fails_after_its_tests_is_named(self):
		self.files(a=OK, b="\timport atexit; atexit.register(lambda: os._exit(3))\n" + OK)
		code, lines = self.run_tests()
		self.assertEqual((1, "factory test: 1 failed: test_b.py: its process ended with exit code 3"), (code, lines[-1]))

	def test_a_test_that_passes_against_its_expected_failure_is_named(self):
		self.files(a=OK, b="\t@unittest.expectedFailure\n\tdef test_fixed(self): pass\n")
		code, lines = self.run_tests()
		self.assertEqual((1, "factory test: 1 failed: test_b.T.test_fixed"), (code, lines[-1]))

	def test_a_file_whose_process_cannot_start_is_named(self):
		self.files(a=OK)
		with mock.patch.object(subprocess, "Popen", side_effect=OSError("no memory")):
			code, lines = self.run_tests()
		self.assertEqual(1, code)
		self.assertEqual("factory test: 1 failed: test_a.py: its process did not start: no memory", lines[-1])

	def test_a_green_run_adds_no_line_even_when_one_file_has_no_test(self):
		self.files(a=OK, empty="\tpass\n")
		code, lines = self.run_tests()
		self.assertEqual(0, code)
		self.assertFalse([line for line in lines if line.startswith("factory test:")])

	def test_only_the_files_the_pattern_matches_run(self):
		self.files(a=OK, b=WRONG)
		code, lines = self.run_tests("test_a.py")
		self.assertEqual(0, code)
		self.assertFalse([line for line in lines if "test_b" in line])

	def test_no_test_at_all_fails(self):
		self.files(empty="\tpass\n")
		for pattern in ("test_empty.py", "test_none.py"):
			code, lines = self.run_tests(pattern)
			self.assertEqual((1, f"factory test: no test ran for {pattern}"), (code, lines[-1]))


class SideBySideTest(RunCase):
	def test_files_overlap_and_are_shown_in_the_order_of_their_names(self):
		"""The first file ends only once the last one ran, so one after the other it would fail."""
		self.files(z="\tdef test_last(self): (HERE / 'z-ran').touch()\n", a="\tdef test_first(self):\n"
			"\t\tend = time.monotonic() + 60\n\t\twhile not (HERE / 'z-ran').exists():\n"
			"\t\t\tself.assertLess(time.monotonic(), end)\n\t\t\ttime.sleep(0.05)\n")
		with mock.patch.object(os, "cpu_count", return_value=2):
			code, lines = self.run_tests()
		self.assertEqual(0, code, lines)
		self.assertEqual(["test_first (test_a.T.test_first) ... ok", "test_last (test_z.T.test_last) ... ok"],
			[line for line in lines if line.endswith(" ... ok")])

	def test_at_most_8_files_and_never_more_than_the_processors(self):
		for processors, files in ((2, 2), (16, 8), (None, 1)):
			with mock.patch.object(os, "cpu_count", return_value=processors):
				self.assertEqual(files, testrun.files_at_once())


class InterruptedTest(RunCase):
	def assert_nothing_left(self) -> None:
		for name in ("file.lock", "child.lock"):
			with host.lock(self.dir / name, wait=30) as free:
				self.assertTrue(free, f"the process holding {name} still runs")

	def test_ctrl_c(self):
		self.files(a=HANG)

		def sleep(_seconds):
			if (self.dir / "hanging").exists():
				raise KeyboardInterrupt
		begin = time.monotonic()
		with mock.patch.object(time, "sleep", sleep), self.assertRaises(KeyboardInterrupt):
			testrun.run(self.dir, "test_*.py", io.StringIO())
		self.assertLess(time.monotonic() - begin, 30, "the run waited for the hung test instead of killing it")
		self.assert_nothing_left()

	def test_the_run_is_killed(self):
		self.files(a=HANG)
		code = ("import sys; from pathlib import Path; sys.path.insert(0, sys.argv[1]); from factory import testrun\n"
			"testrun.run(Path(sys.argv[2]), 'test_*.py')")
		tmp = {k: str(self.dir) for k in ("TEMP", "TMP", "TMPDIR")}  # a killed run cannot delete its temporary folder
		p = subprocess.Popen([sys.executable, "-I", "-c", code, str(FACTORY_DIR / "py"), str(self.dir)], env={**os.environ, **tmp},
			stderr=subprocess.DEVNULL)
		try:
			while not (self.dir / "hanging").exists():
				self.assertIsNone(p.poll(), "the run ended before its test hung")
				time.sleep(0.05)
		finally:
			p.kill()
			p.wait()
		self.assert_nothing_left()


if __name__ == "__main__":
	unittest.main()
