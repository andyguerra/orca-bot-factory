"""write_atomic and delete while another process holds the file. On Windows a virus scanner or indexer that opens a file just after it
was written makes the next rename over it fail with "Access is denied" for some milliseconds (#105)."""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from factory import host


class WriteAtomicTest(unittest.TestCase):
	def setUp(self):
		tmp = tempfile.TemporaryDirectory()
		self.addCleanup(tmp.cleanup)
		self.file = Path(tmp.name) / "qa.lease"
		self.file.write_text("old", encoding="utf-8")

	def write(self, refusals: int, windows: bool = True) -> None:
		"""write_atomic("new") on a machine that refuses the first `refusals` renames, with a clock that only sleep moves."""
		clock, left, real = [0.0], [refusals], os.replace

		def replace(src, dst):
			if left[0] > 0:
				left[0] -= 1
				raise PermissionError(13, "Access is denied", str(dst))
			real(src, dst)

		def sleep(seconds):
			clock[0] += seconds

		with mock.patch.object(host, "WINDOWS", windows), mock.patch.object(os, "replace", replace), \
				mock.patch.object(host.time, "sleep", sleep), mock.patch.object(host.time, "monotonic", lambda: clock[0]):
			host.write_atomic(self.file, "new")

	def test_a_file_held_for_a_moment_is_still_written(self):
		self.write(refusals=3)
		self.assertEqual("new", self.file.read_text(encoding="utf-8"))

	def test_a_file_that_stays_refused_raises_and_keeps_the_old_text(self):
		with self.assertRaises(PermissionError):
			self.write(refusals=10**6)
		self.assertEqual("old", self.file.read_text(encoding="utf-8"))
		self.assertEqual([self.file], list(self.file.parent.iterdir()), "the temporary file is left behind")

	def test_elsewhere_a_refusal_is_final(self):
		with self.assertRaises(PermissionError):
			self.write(refusals=1, windows=False)


class RetryHeldTest(unittest.TestCase):
	def held_for(self, seconds: float, windows: bool = True) -> float:
		"""retry_held on a file another process lets go of after `seconds`; returns when it got through."""
		clock = [0.0]

		def act():
			if clock[0] < seconds:
				raise PermissionError(13, "in use")
			return clock[0]

		def sleep(s):
			clock[0] += s

		with mock.patch.object(host, "WINDOWS", windows), mock.patch.object(host.time, "sleep", sleep), \
				mock.patch.object(host.time, "monotonic", lambda: clock[0]):
			return host.retry_held(act)

	def test_the_limit_is_2_seconds(self):
		self.assertGreaterEqual(self.held_for(1.9), 1.9)
		with self.assertRaises(PermissionError):
			self.held_for(2.1)

	def test_elsewhere_a_refusal_is_final(self):
		with self.assertRaises(PermissionError):
			self.held_for(0.001, windows=False)


@unittest.skipUnless(host.WINDOWS, "only Windows refuses to delete an open file")
class HeldByAnotherProcessTest(unittest.TestCase):
	def test_a_file_held_for_150_ms_is_deleted(self):
		with tempfile.TemporaryDirectory() as tmp:
			file = Path(tmp) / "qa.lease"
			file.write_text("old", encoding="utf-8")
			hold = "import sys, time\nf = open(sys.argv[1])\nprint('held', flush=True)\nsys.stdin.readline()\ntime.sleep(0.15)"
			with subprocess.Popen([sys.executable, "-I", "-c", hold, str(file)], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as p:
				p.stdout.readline()
				with self.assertRaises(PermissionError):
					file.unlink()
				p.stdin.write(b"\n")
				p.stdin.flush()
				host.delete(file)
			self.assertFalse(file.exists())


if __name__ == "__main__":
	unittest.main()
