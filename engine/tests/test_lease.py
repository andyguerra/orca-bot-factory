"""A run's lease token touches only its own lease: start marks it, done releases it, an older run's token changes nothing.
The cases where the scheduler releases a lease and dispatches a new run are in test_tick.py."""
from __future__ import annotations

import subprocess
import unittest

from factory import host, lease
from factorytest import TempRepo


def factory_cmd(r: TempRepo, *args: str) -> subprocess.CompletedProcess:
	launcher = r.factory / "bin" / ("factory.cmd" if host.WINDOWS else "factory")
	return subprocess.run([str(launcher), *args], capture_output=True, text=True, encoding="utf-8")


class LeaseTest(unittest.TestCase):
	def test_start_and_done_only_for_the_current_run(self):
		with TempRepo() as r:
			st = r.ctx().state_dir
			lease.write(st, "qa", 1000, 900, "auto-1", "codex")
			self.assertFalse(lease.start(st, lease.Token("qa", 123)))
			self.assertNotIn("started", lease.read(st, "qa"))
			self.assertTrue(lease.start(st, lease.Token("qa", 1000)))
			self.assertIn("started", lease.read(st, "qa"))
			self.assertFalse(lease.done(st, lease.Token("qa", 123)))
			self.assertIsNotNone(lease.read(st, "qa"))
			self.assertTrue(lease.done(st, lease.Token("qa", 1000)))
			self.assertIsNone(lease.read(st, "qa"))
			self.assertFalse(lease.done(st, lease.Token("none", 1)))

	def test_token_must_be_key_and_number(self):
		for bad in ("qa", "qa:", "qa:x1", ":12", "Q A:1"):
			with self.subTest(bad=bad), self.assertRaises(lease.BadToken):
				lease.Token.parse(bad)
		self.assertEqual(lease.Token("build-opus", 42), lease.Token.parse("build-opus:42"))

	def test_command_line(self):
		"""The run calls `factory lease done <key>:<at>` in RUN.md step 5, from any shell; a bad token is refused."""
		with TempRepo() as r:
			st = r.ctx().state_dir
			lease.write(st, "qa", 1000, 900, "auto-1", "codex")
			self.assertEqual(0, factory_cmd(r, "lease", "done", "qa:123").returncode)
			self.assertIsNotNone(lease.read(st, "qa"))
			self.assertEqual(0, factory_cmd(r, "lease", "done", "qa:1000").returncode)
			self.assertIsNone(lease.read(st, "qa"))
			self.assertEqual(0, factory_cmd(r, "lease", "done", "nothing:1").returncode)
			bad = factory_cmd(r, "lease", "done", "qa")
			self.assertEqual(1, bad.returncode)
			self.assertIn("<key>:<at>", bad.stderr)


if __name__ == "__main__":
	unittest.main()
