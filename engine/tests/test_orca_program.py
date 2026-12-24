"""Which program the engine starts for the Orca command it is given (GHSA-wmhx-9932-mp65)."""
from __future__ import annotations

import contextlib
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from factory import host, status, tick
from factory.orca import Orca
from factorytest import TempRepo


class OrcaProgramTest(unittest.TestCase):
	def setUp(self):
		tmp = tempfile.TemporaryDirectory()
		self.addCleanup(tmp.cleanup)
		self.bin = Path(tmp.name).resolve()

	def add(self, name: str) -> str:
		path = self.bin / name
		path.write_text("", encoding="utf-8")
		path.chmod(0o755)
		return str(path)

	def program(self, exe: str, windows: bool = True) -> str:
		with mock.patch.object(host, "WINDOWS", windows):
			return host.orca_program(exe)

	def test_a_batch_file_stands_for_the_exe_beside_it(self):
		exe = self.add("orca.exe")
		for name in ("orca.cmd", "orca.bat", "orca.CMD", "orca.cmd ", "orca.cmd.", "orca.cmd . "):
			with self.subTest(name=name):
				self.assertEqual(exe, self.program(str(self.bin / name)))

	def test_a_batch_file_alone_is_refused_with_what_to_change(self):
		for name in ("orca.cmd", "orca.bat", "orca.CMD", "orca.cmd ", "orca.cmd.", "orca.cmd . "):
			with self.subTest(name=name), self.assertRaisesRegex(OSError, r"set ORCA to the full path of orca\.exe"):
				self.program(str(self.bin / name))

	def test_any_other_command_is_started_as_given(self):
		for exe in ("orca", "my-orca", str(self.bin / "orca.exe")):
			self.assertEqual(exe, self.program(exe))
		self.assertEqual("/opt/orca.cmd", self.program("/opt/orca.cmd", windows=False))


@unittest.skipUnless(host.WINDOWS, "batch files run on Windows only")
class EveryWayInTest(unittest.TestCase):
	"""However the engine comes by a batch file, no call starts it."""

	def setUp(self):
		repo = TempRepo()
		self.addCleanup(repo.close)
		self.repo, self.bin, self.ran = repo, repo.tmp / "wrapper", repo.tmp / "wrapper-ran"
		self.bin.mkdir()
		self.cmd = self.bin / "orca.cmd"
		self.cmd.write_text(f'@echo ran>"{self.ran}"\r\n', encoding="utf-8")

	def ways_in(self):
		path = os.pathsep.join([str(self.bin), os.environ["PATH"]])
		with mock.patch.dict(os.environ, {"ORCA": str(self.cmd)}):
			yield "ORCA", Orca()
		with mock.patch.dict(os.environ, {"ORCA": "", "PATH": path}):
			yield "PATH", Orca()
		with mock.patch.dict(os.environ, {"PATH": path}):
			yield "a bare name", Orca("orca.cmd")
		yield "an argument", Orca(str(self.cmd))
		yield "the scheduler", tick.real_deps(self.repo.ctx(), {"ORCA": str(self.cmd)}).orca

	def test_the_batch_file_is_refused(self):
		for way, orca in self.ways_in():
			with self.subTest(way=way):
				why = orca.add_references("C:/w", ["https://github.com/o/r/issues/1"])
				self.assertFalse(self.ran.exists(), "the batch file was started")
				self.assertIn("set ORCA to the full path of orca.exe", why)

	def test_factory_status_says_what_to_change(self):
		err = io.StringIO()
		self.repo.append_config(f'FACTORY_MAIN_CHECKOUT="{self.repo.root.as_posix()}"\n')
		with contextlib.redirect_stderr(err):
			self.assertIsNone(status.status(self.repo.ctx(), Orca(str(self.cmd)))["automations"])
		self.assertIn("set ORCA to the full path of orca.exe", err.getvalue())

	def test_the_exe_beside_it_is_started_instead(self):
		fake = Path(self.repo.fake_orca_env()["ORCA"])
		self.cmd = fake.with_suffix(".cmd")
		self.bin = fake.parent
		self.cmd.write_text(f'@echo ran>"{self.ran}"\r\n', encoding="utf-8")
		for way, orca in self.ways_in():
			with self.subTest(way=way):
				why = orca.add_references("C:/w", ["https://github.com/o/r/issues/1"])
				self.assertFalse(self.ran.exists(), "the batch file was started")
				self.assertIn("fake orca: reference add", why)
