"""A run's lease token touches only its own lease: start marks it, done releases it, an older run's token changes nothing.
The cases where the scheduler releases a lease and dispatches a new run are in test_tick.py."""
from __future__ import annotations

import unittest
from pathlib import Path
from unittest import mock

from factory import host, lease
from factorytest import TempRepo


def refuse_first(real, errors: list[OSError]):
	def call(*args, **kw):
		if errors:
			raise errors.pop()
		return real(*args, **kw)
	return call


class LeaseTest(unittest.TestCase):
	def test_start_and_done_only_for_the_current_run(self):
		with TempRepo() as r:
			st = r.ctx().state_dir
			lease.write(st, "qa", 1000, 900, "auto-1", "codex")
			self.assertFalse(lease.start(st, lease.Token("qa", 123)))
			self.assertNotIn("started", lease.read(st, "qa"))
			self.assertTrue(lease.start(st, lease.Token("qa", 1000)))
			self.assertIn("started", lease.read(st, "qa"))
			self.assertNotIn("session", lease.read(st, "qa"))
			lease.start(st, lease.Token("qa", 1000), session="chat-1")
			self.assertEqual("chat-1", lease.read(st, "qa")["session"])
			self.assertFalse(lease.done(st, lease.Token("qa", 123)))
			self.assertIsNotNone(lease.read(st, "qa"))
			self.assertTrue(lease.done(st, lease.Token("qa", 1000)))
			self.assertIsNone(lease.read(st, "qa"))
			self.assertFalse(lease.done(st, lease.Token("none", 1)))

	def test_a_chats_lease_is_lost_only_while_another_run_holds_the_station(self):
		with TempRepo() as r:
			st = r.ctx().state_dir
			self.assertIsNone(lease.lost(st, "chat-1"))  # nothing recorded yet
			lease.write(st, "qa", 1000, 900, "auto-1", "codex")
			lease.record_chat(st, "chat-1", "qa:1000")
			self.assertIsNone(lease.lost(st, "chat-1"))
			lease.done(st, lease.Token("qa", 1000))
			self.assertIsNone(lease.lost(st, "chat-1"))
			lease.write(st, "qa", 2000, 1900, "auto-2", "codex")
			self.assertEqual(lease.Token("qa", 1000), lease.lost(st, "chat-1"))
			self.assertIsNone(lease.lost(st, "chat-2"))
			lease.path(st, "qa").write_text("not a lease", encoding="utf-8")
			self.assertIsNone(lease.lost(st, "chat-1"))

	def test_a_chats_latest_start_counts(self):
		with TempRepo() as r:
			st = r.ctx().state_dir
			lease.write(st, "qa", 2000, 1900, "auto-2", "codex")
			for token, lost in (("qa:1000", True), ("qa:2000", False), ("qa:1000", True), ("", False), ("qa", False)):
				lease.record_chat(st, "chat-1", token)
				self.assertEqual(lost, lease.lost(st, "chat-1") is not None, token)

	def test_a_broken_line_in_the_chats_file_is_skipped(self):
		with TempRepo() as r:
			st = r.ctx().state_dir
			lease.write(st, "qa", 2000, 1900, "auto-2", "codex")
			lease.record_chat(st, "chat-1", "qa:1000")
			with open(lease.chats(st), "a", encoding="utf-8") as f:
				f.write('{"session":"chat-1","lea\n[]\n')
			self.assertIsNotNone(lease.lost(st, "chat-1"))

	def test_the_workspaces_leases_hold(self):
		with TempRepo() as r:
			st = r.ctx().state_dir
			self.assertEqual(set(), lease.workspaces(st))
			lease.write(st, "qa", 1000, 900, "auto-1", "codex")
			lease.write(st, "ship", 1000, 900, "auto-2", "sonnet")
			lease.start(st, lease.Token("qa", 1000), ws="bot-qa-1")
			self.assertEqual({"bot-qa-1"}, lease.workspaces(st))
			lease.start(st, lease.Token("qa", 1000))
			self.assertEqual({"bot-qa-1"}, lease.workspaces(st))
			lease.path(st, "ship").write_text("not json", encoding="utf-8")
			self.assertIsNone(lease.workspaces(st))

	def test_done_waits_for_a_lease_held_for_a_moment(self):
		"""Another process refuses the first read and the first delete of the file (#212)."""
		with TempRepo() as r:
			st = r.ctx().state_dir
			lease.write(st, "qa", 1000, 900, "auto-1", "codex")
			refused = [PermissionError(13, "in use")]
			with mock.patch.object(host, "WINDOWS", True), \
					mock.patch.object(Path, "read_text", refuse_first(Path.read_text, list(refused))), \
					mock.patch.object(Path, "unlink", refuse_first(Path.unlink, list(refused))):
				self.assertTrue(lease.done(st, lease.Token("qa", 1000)))
			self.assertFalse(lease.path(st, "qa").exists())

	def test_done_on_a_lease_that_stays_unreadable_does_not_pass_for_released(self):
		with TempRepo() as r:
			st = r.ctx().state_dir
			lease.write(st, "qa", 1000, 900, "auto-1", "codex")
			with mock.patch.object(host, "WINDOWS", False), \
					mock.patch.object(Path, "read_text", side_effect=PermissionError(13, "in use")), self.assertRaises(PermissionError):
				lease.done(st, lease.Token("qa", 1000))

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
			self.assertEqual(0, r.run_factory("lease", "done", "qa:123").returncode)
			self.assertIsNotNone(lease.read(st, "qa"))
			self.assertEqual(0, r.run_factory("lease", "done", "qa:1000").returncode)
			self.assertIsNone(lease.read(st, "qa"))
			self.assertEqual(0, r.run_factory("lease", "done", "nothing:1").returncode)
			bad = r.run_factory("lease", "done", "qa")
			self.assertEqual(1, bad.returncode)
			self.assertIn("<key>:<at>", bad.stderr.decode("utf-8"))


if __name__ == "__main__":
	unittest.main()
