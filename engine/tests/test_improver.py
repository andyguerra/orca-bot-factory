"""improver-mark (the Improver's time mark) and has-improve (its precheck). improver-mark ported from the old
improver-mark-test.sh, each test naming its check; has-improve had no test."""
from __future__ import annotations

import os
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

from factory import has_improve, host, improver_mark, runlog
from factory.errors import Usage
from factory.ports import Unverified
from fakegithub import Rig

T0 = datetime(2023, 11, 14, 10, 0, 0, tzinfo=timezone.utc)


def at(seconds: int) -> datetime:
	return T0 + timedelta(seconds=seconds)


def stamp(t: datetime) -> str:
	return t.strftime("%Y-%m-%dT%H:%M:%SZ")


class ImproverCase(unittest.TestCase):
	@classmethod
	def setUpClass(cls):
		cls.rig = Rig()

	@classmethod
	def tearDownClass(cls):
		cls.rig.close()

	def setUp(self):
		self.rig.reset()
		self.ctx = self.rig.ctx
		for name in ("improver-start", "improver-last"):
			(self.ctx.state_dir / name).unlink(missing_ok=True)

	def mark(self, *args: str, now: datetime = T0) -> None:
		self.assertEqual(0, improver_mark.run(self.ctx, list(args), now))

	def last(self) -> str:
		return (self.ctx.state_dir / "improver-last").read_text(encoding="utf-8").strip()


class ImproverMarkTest(ImproverCase):
	def test_the_mark_is_the_runs_start_time(self):
		"""a run that opens no issue: begin then mark -> mark = the run's start time"""
		self.mark("begin", now=at(0))
		self.mark(now=at(1))
		self.assertEqual(stamp(at(0)), self.last())

	def test_an_event_during_the_run_is_newer_than_the_mark(self):
		"""an event during the run (after begin) is still newer than the mark"""
		self.mark("begin", now=at(0))
		event = stamp(at(1))
		self.mark(now=at(2))
		self.assertGreater(event, self.last())

	def test_overlapping_runs_still_leave_the_event_newer_than_the_mark(self):
		"""two overlapping runs (A begin, B begin, A closes, event, B closes): the event is still newer than the mark"""
		self.mark("begin", now=at(0))
		self.mark("begin", now=at(1))
		self.mark(now=at(2))
		event = stamp(at(3))
		self.mark(now=at(4))
		self.assertGreater(event, self.last())

	def test_without_begin_the_old_mark_stays(self):
		"""a run that skipped begin: no new mark"""
		self.mark("begin", now=at(0))
		self.mark(now=at(1))
		before = self.last()
		self.mark(now=at(5))
		self.assertEqual(before, self.last())

	def test_a_start_time_held_for_a_moment_is_still_moved(self):
		"""Another process has improver-start open when the run ends (#212)."""
		self.mark("begin", now=at(0))
		real, refusals = os.replace, [PermissionError(13, "in use")]

		def replace(src, dst):
			if refusals:
				raise refusals.pop()
			real(src, dst)

		with mock.patch.object(host, "WINDOWS", True), mock.patch.object(os, "replace", replace):
			self.mark(now=at(1))
		self.assertEqual(stamp(at(0)), self.last())

	def test_begin_writes_the_start_time_and_the_end_moves_it(self):
		self.mark("begin", now=at(7))
		self.assertEqual(stamp(at(7)) + "\n", (self.ctx.state_dir / "improver-start").read_text(encoding="utf-8"))
		self.mark(now=at(9))
		self.assertFalse((self.ctx.state_dir / "improver-start").exists())

	def test_an_argument_other_than_begin_is_a_usage_error(self):
		with self.assertRaises(Usage):
			improver_mark.run(self.ctx, ["end"])

	def test_the_launcher_runs_it_end_to_end(self):
		"""factory improver-mark begin, then factory improver-mark, through the launcher"""
		self.assertEqual(0, self.rig.repo.run_factory("improver-mark", "begin").returncode)
		start = (self.ctx.state_dir / "improver-start").read_text(encoding="utf-8").strip()
		self.assertEqual(0, self.rig.repo.run_factory("improver-mark").returncode)
		self.assertEqual(start, self.last())


class HasImproveTest(ImproverCase):
	def has(self) -> int:
		return has_improve.run(self.ctx, self.rig.tracker, self.rig.forge, [])

	def incident(self, result: str, when: datetime = at(60)) -> None:
		runlog.append(self.ctx, "shipper", "pr#1", result, now=when)

	def test_nothing_to_look_at_is_no_work(self):
		self.assertEqual(1, self.has())

	def test_feedback_on_an_issue_is_work_whoever_wrote_it(self):
		self.gh = self.rig.gh
		self.gh.add_issue(number=1, labels=["factory:feedback"], author="stranger")
		self.assertEqual(0, self.has())

	def test_feedback_on_a_pull_request_is_work(self):
		self.rig.gh.add_pr(number=2, labels=["factory:feedback"])
		self.assertEqual(0, self.has())

	def test_handled_feedback_is_not(self):
		self.rig.gh.add_issue(number=1, labels=["factory:feedback"], state="closed")
		self.rig.gh.add_pr(number=2, labels=[])
		self.assertEqual(1, self.has())

	def test_each_kind_of_incident_is_work(self):
		"""by the line's outcome: changes, failed, blocked, needs-human"""
		for result in ("changes", "noship", "fail:verify", "deps-error", "blocked:merge", "needs-human", "stuck"):
			self.rig.reset()
			self.incident(result)
			self.assertEqual(0, self.has(), result)

	def test_an_ordinary_result_is_not(self):
		for result in ("merged", "claimed", "opened", "pass", "stale", "lease-lost", "wip-full", "revert"):
			self.incident(result)
		self.assertEqual(1, self.has())

	def test_a_review_send_back_is_work_until_a_run_handles_it(self):
		"""#27: a send-back logs result `changes`, which the old result pattern never matched"""
		runlog.append(self.ctx, "review", "pr#22", "changes", "0", now=at(30))
		self.assertEqual(0, self.has())
		self.mark("begin", now=at(60))
		self.mark(now=at(90))
		self.assertEqual(1, self.has())

	def test_an_incident_the_last_run_already_covered_is_not(self):
		self.incident("stuck", at(60))
		(self.ctx.state_dir / "improver-last").write_text(stamp(at(120)) + "\n", encoding="utf-8")
		self.assertEqual(1, self.has())

	def test_an_incident_during_the_run_wakes_the_next_one(self):
		"""has-improve sees an event after the mark improver-mark left (the start time)"""
		self.mark("begin", now=at(0))
		self.incident("stuck", at(30))
		self.mark(now=at(60))
		self.assertEqual(0, self.has())

	def mark(self, *args: str, now: datetime = T0) -> None:
		improver_mark.run(self.ctx, list(args), now)

	def test_without_a_mark_every_incident_is_new(self):
		self.incident("stuck", datetime(2001, 1, 1, tzinfo=timezone.utc))
		self.assertEqual(0, self.has())

	def test_an_unreadable_tracker_is_not_taken_for_no_work(self):
		self.rig.gh.signed_out = True
		with self.assertRaises(Unverified):
			self.has()

	def test_arguments_are_a_usage_error(self):
		with self.assertRaises(Usage):
			has_improve.run(self.ctx, self.rig.tracker, self.rig.forge, ["x"])


if __name__ == "__main__":
	unittest.main()
