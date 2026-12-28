"""write_atomic while another process holds the file. On Windows a virus scanner or indexer that opens a file just after it
was written makes the next rename over it fail with "Access is denied" for some milliseconds (#105)."""
from __future__ import annotations

import os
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

	def test_elsewhere_a_refusal_is_final(self):
		with self.assertRaises(PermissionError):
			self.write(refusals=1, windows=False)


if __name__ == "__main__":
	unittest.main()
