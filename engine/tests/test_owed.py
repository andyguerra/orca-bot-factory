"""Needs you flags owed by a command that runs outside a bot's chat (#163): kept, then raised once from the next chat that can."""
from __future__ import annotations

import contextlib
import io
import subprocess
import sys
import unittest
from unittest import mock

from factory import cli, notify, owed
from fakegithub import Rig
from test_needs_you import FakeItems
from test_tick import Rig as TickRig, at

NEEDS_HUMAN, LEFT = notify.needs_human, notify.left_needs_human  # taken before a Rig replaces them with its recorders
REASON = "PR #7 could not be merged (conflict?)"


class OwedCase(unittest.TestCase):
	@classmethod
	def setUpClass(cls):
		cls.rig = Rig()

	@classmethod
	def tearDownClass(cls):
		cls.rig.close()

	def setUp(self):
		self.rig.reset()
		self.ctx, self.gh = self.rig.ctx, self.rig.gh
		for f in owed.flags(self.ctx):
			owed.drop(self.ctx, f["link"])
		self.gh.add_pr(number=7, labels=["factory:needs-human"])
		self.link = self.rig.forge.get("7").url
		self.alerts: list = []

	def needs_human(self, orca: FakeItems, reason: str = REASON, ask: str = "") -> None:
		def toast(cmd, **_):
			self.alerts.append(cmd)
			return subprocess.CompletedProcess(cmd, 0, "", "")
		with contextlib.redirect_stderr(io.StringIO()):
			NEEDS_HUMAN(self.ctx, "pr#7", "7", reason, toast, link=self.link, title="PR #7: t", ask=ask, orca=orca.orca())

	def pay(self, orca: FakeItems) -> str:
		out = io.StringIO()
		with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
			owed.pay(self.ctx, self.rig.tracker, self.rig.forge, orca.orca())
		return out.getvalue()


class PayTest(OwedCase):
	def test_outside_a_chat_the_alert_shows_and_the_flag_is_owed_until_a_chat_raises_it_once(self):
		self.needs_human(FakeItems(me=None))
		self.assertEqual([notify.call(sys.platform, "needs-human: #7", REASON)], self.alerts)
		self.assertEqual([self.link], [f["link"] for f in owed.flags(self.ctx)])
		self.assertIn("still owed", self.pay(FakeItems(me=None)))
		laurie = FakeItems(me="Laurie", bots=("Laurie",))
		self.assertIn("raised", self.pay(laurie))
		self.assertEqual("", self.pay(laurie))
		(it,) = laurie.items
		self.assertEqual(("PR #7: t", "needs-you", [self.link], [REASON]), (it["title"], it["status"], it["links"], it["comments"]))

	def test_the_question_of_an_owed_flag_is_asked_when_it_is_raised(self):
		self.needs_human(FakeItems(me=None), ask="May PR #7 be merged?")
		orca = FakeItems()
		self.pay(orca)
		(event,) = orca.items[0]["events"]
		self.assertEqual("May PR #7 be merged?", event["data"]["ask"]["questions"][0]["prompt"])

	def test_a_flag_whose_work_left_needs_human_on_GitHub_is_not_raised(self):
		for change in ({"labels": ["factory:rework"]}, {"labels": ["factory:needs-human"], "state": "closed"}):
			with self.subTest(change):
				self.setUp()
				self.needs_human(FakeItems(me=None))
				self.gh.add_pr(number=7, **change)
				laurie = FakeItems(me="Laurie")
				self.pay(laurie)
				self.assertEqual(([], []), (laurie.items, owed.flags(self.ctx)))

	def test_leaving_needs_human_through_the_factory_forgets_the_flag(self):
		self.needs_human(FakeItems(me=None))
		LEFT(self.ctx, self.link, "rework", orca=FakeItems(me="Monica").orca())
		self.assertEqual([], owed.flags(self.ctx))

	def test_a_flag_raised_from_a_chat_settles_the_owed_one(self):
		self.needs_human(FakeItems(me=None))
		self.needs_human(FakeItems())
		self.assertEqual([], owed.flags(self.ctx))

	def test_a_flag_whose_work_cannot_be_read_stays_owed(self):
		owed.owe(self.ctx, "pr#404", self.link, "t", "why")
		laurie = FakeItems(me="Laurie")
		self.assertIn("could not read pr#404", self.pay(laurie))
		self.assertEqual(([], 1), (laurie.items, len(owed.flags(self.ctx))))


class FileErrorTest(OwedCase):
	"""A flag's file that another process holds open (Windows) is logged; the caller's own work goes on."""

	def errors(self) -> str:
		return (self.ctx.logs / "errors.log").read_text(encoding="utf-8")

	def test_a_flag_that_cannot_be_forgotten_does_not_stop_the_caller(self):
		self.needs_human(FakeItems(me=None))
		laurie = FakeItems()
		with mock.patch.object(owed.Path, "unlink", side_effect=PermissionError("in use")):
			self.needs_human(laurie)
			LEFT(self.ctx, self.link, "rework", orca=laurie.orca())
		self.assertEqual("done", laurie.items[0]["status"])
		self.assertIn("could not be removed: in use", self.errors())

	def test_a_flag_that_cannot_be_kept_does_not_stop_the_caller(self):
		with mock.patch.object(owed.host, "write_atomic", side_effect=PermissionError("disk is read-only")):
			self.needs_human(FakeItems(me=None))
		self.assertIn(self.link, self.errors())
		self.assertIn("disk is read-only", self.errors())

	def test_a_file_that_is_no_flag_is_removed_and_one_that_cannot_be_read_is_kept(self):
		self.needs_human(FakeItems(me=None))
		(good,) = (self.ctx.state_dir / "owed-flags").glob("*.json")
		for text in ("not JSON", "[]", '{"link": "x"}'):
			bad = good.with_name("bad.json")
			bad.write_text(text, encoding="utf-8")
			self.assertEqual([self.link], [f["link"] for f in owed.flags(self.ctx)])
			self.assertFalse(bad.exists())
		with mock.patch.object(owed.Path, "read_text", side_effect=PermissionError("in use")):
			self.assertEqual([], owed.flags(self.ctx))
		self.assertTrue(good.exists())


class MedicStartTest(OwedCase):
	def test_a_medic_run_raises_them_when_it_starts_and_another_station_does_not(self):
		self.needs_human(FakeItems(me=None))
		with mock.patch.object(cli.context, "load", lambda _: self.ctx), mock.patch.object(cli.workspace, "start"), \
				mock.patch("factory.trackers.load", lambda _: (self.rig.tracker, self.rig.forge)), \
				mock.patch.object(owed.orcas, "raise_needs_you", return_value=True) as raised, contextlib.redirect_stdout(io.StringIO()):
			cli.main(["start", "qa"])
			raised.assert_not_called()
			self.assertEqual(0, cli.main(["start", "medic"]))
			raised.assert_called_once()
		self.assertEqual([], owed.flags(self.ctx))


class AlarmTest(unittest.TestCase):
	"""The Medic did not come within the hour: the tick starts the alarm run, once a day for the same flag."""

	def test_a_flag_still_owed_after_an_hour_alarms_once_a_day(self):
		r = TickRig()
		self.addCleanup(r.close)
		with mock.patch.object(owed.time, "time", lambda: at("2026-11-30 10:00")):
			owed.owe(r.ctx, "issue#3", "https://github.com/acme/app/issues/3", "t", "why")
		self.assertEqual(1, r.tick("2026-11-30 10:55"))
		self.assertEqual(0, r.tick("2026-11-30 11:00"))
		self.assertIn("alarm: owed flag: https://github.com/acme/app/issues/3 waits on the owner", r.error_log())
		self.assertEqual(1, r.tick("2026-11-30 13:00"))
		self.assertEqual(0, r.tick("2026-12-01 11:00"))


if __name__ == "__main__":
	unittest.main()
