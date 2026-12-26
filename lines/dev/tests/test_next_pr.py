"""next-pr (the Reviewer's, QA's and the Shipper's picker) over the GitHub fake. The QA picker checks come from
the old mouse-test.sh; the mouse lock itself is tested in test_mouse.py."""
from __future__ import annotations

import contextlib
import io
import unittest

from factory import host
from factory.errors import Die, Usage
from fakegithub import Rig, cut_off, no_user, not_json
from line import mouse, next_pr
from linerig import as_run


class NextPrTest(unittest.TestCase):
	@classmethod
	def setUpClass(cls):
		cls.rig = Rig()

	@classmethod
	def tearDownClass(cls):
		cls.rig.close()

	def setUp(self):
		self.addCleanup(host.remove_tree, mouse.lock_dir(self.rig.ctx))  # Rig.reset cannot remove a lock directory
		self.rig.reset()
		self.gh = self.rig.gh

	def pr(self, n: int, *labels: str) -> None:
		self.gh.add_pr(number=n, labels=list(labels))

	def next_pr(self, *args: str):
		"""(exit code, what it printed)"""
		out = io.StringIO()
		with contextlib.redirect_stdout(out):
			rc = next_pr.run(self.rig.ctx, self.rig.tracker, self.rig.forge, list(args))
		return rc, out.getvalue().strip()

	def test_other_review_rework_needs_human_do_not_jump_ahead_falls_back_to_factory_qa(self):
		"""other review/rework/needs-human do not jump ahead, falls back to factory:qa"""
		self.pr(1, "factory:review", "qa:mouse-ok")
		self.pr(2, "factory:rework", "qa:mouse-ok")
		self.pr(4, "factory:needs-human", "qa:mouse-ok")
		self.pr(6, "factory:qa", "size:S")
		self.assertEqual((0, "6"), self.next_pr("qa"))

	def mouse_fixture(self) -> None:
		self.pr(1, "factory:review", "qa:mouse-ok")
		self.pr(5, "factory:needs-human", "qa:needs-mouse", "qa:mouse-ok")
		self.pr(6, "factory:qa", "size:S")

	def test_needs_human_waiting_for_the_mouse_goes_first(self):
		"""needs-human waiting for the mouse goes first"""
		self.mouse_fixture()
		self.assertEqual("5", self.next_pr("qa")[1])

	def test_while_a_run_holds_the_mouse_the_waiting_PR_is_not_picked(self):
		self.mouse_fixture()
		self.pr(8, "factory:needs-human", "qa:needs-mouse", "qa:mouse-ok")
		run = as_run(self.rig.ctx)
		mouse.claim(run, self.rig.forge, "8")
		self.assertEqual((0, "6"), self.next_pr("qa"))
		self.gh.items[6]["labels"] = ["factory:approved"]
		self.assertEqual((1, ""), self.next_pr("qa"))
		mouse.release(run, "8")
		self.assertEqual((0, "5"), self.next_pr("qa"))
		self.assertIn("qa:mouse-ok", self.gh.labels(5))

	def test_size_filter_still_applies_S(self):
		"""size filter still applies (S)"""
		self.mouse_fixture()
		self.assertEqual("6", self.next_pr("qa", "S")[1])

	def test_size_filter_still_applies_M(self):
		"""size filter still applies (M)"""
		self.mouse_fixture()
		self.assertEqual("5", self.next_pr("qa", "M")[1])

	def test_the_Reviewer_ignores_the_mouse_label(self):
		"""the Reviewer ignores the mouse label"""
		self.mouse_fixture()
		self.assertEqual("1", self.next_pr("review")[1])

	def test_no_QA_PR_means_exit_1(self):
		"""no QA PR means exit 1"""
		self.pr(1, "factory:review", "qa:mouse-ok")
		self.assertEqual((1, ""), self.next_pr("qa"))

	def test_a_PR_lent_the_mouse_at_qa_goes_before_an_older_one(self):
		self.pr(3, "factory:qa")
		self.pr(9, "factory:qa", "qa:mouse-ok")
		self.assertEqual("9", self.next_pr("qa")[1])

	def test_the_oldest_pr_at_the_stage_is_taken_and_the_stage_decides(self):
		self.pr(9, "factory:approved")
		self.pr(4, "factory:approved")
		self.pr(2, "factory:qa")
		self.gh.add_issue(number=1, labels=["factory:approved"])
		self.assertEqual("4", self.next_pr("approved")[1])

	def waiting(self, stage: str, *prs: tuple[int, int, str], flags: tuple[str, ...] = ()) -> None:
		"""PRs at `stage`, each (PR, its issue, the issue's priority label or ""). A higher PR number is a newer PR."""
		for pr, issue, priority in prs:
			self.gh.add_issue(number=issue, labels=[f"factory:{stage}", *([priority] if priority else [])])
			self.gh.add_pr(number=pr, labels=[f"factory:{stage}", *flags], branch=f"factory/{issue}-work")

	def test_review_qa_and_ship_take_the_newer_pr_of_a_high_priority_issue_first(self):
		for stage in ("review", "qa", "approved"):
			with self.subTest(stage=stage):
				self.rig.reset()
				self.gh = self.rig.gh
				self.waiting(stage, (10, 1, ""), (20, 2, "priority:high"))
				self.assertEqual("20", self.next_pr(stage)[1])

	def test_a_low_priority_pr_comes_after_a_normal_one_even_when_older(self):
		self.waiting("review", (10, 1, "priority:low"), (20, 2, ""))
		self.assertEqual("20", self.next_pr("review")[1])

	def test_within_the_same_priority_the_oldest_pr_comes_first(self):
		self.waiting("review", (10, 1, "priority:high"), (20, 2, "priority:high"), (30, 3, ""))
		self.assertEqual("10", self.next_pr("review")[1])

	def test_a_label_changed_after_the_pr_was_opened_counts(self):
		self.waiting("review", (10, 1, ""), (20, 2, ""))
		self.gh.items[2]["labels"].append("priority:high")
		self.assertEqual("20", self.next_pr("review")[1])

	def test_a_pr_with_no_issue_or_an_unreadable_one_counts_as_normal(self):
		self.gh.add_pr(number=10, labels=["factory:review"], branch="owner/hand-made", body="no mark")
		self.gh.add_pr(number=11, labels=["factory:review"], branch="factory/9-gone")  # no issue #9
		self.waiting("review", (20, 2, "priority:low"))
		self.assertEqual("10", self.next_pr("review")[1])
		self.gh.items[10]["state"] = "closed"
		self.assertEqual("11", self.next_pr("review")[1])

	def test_a_pr_with_no_issue_waits_behind_a_newer_high_priority_one_but_not_behind_a_newer_normal_one(self):
		for priority, first in (("priority:high", "20"), ("", "10")):
			with self.subTest(priority=priority):
				self.rig.reset()
				self.gh = self.rig.gh
				self.gh.add_pr(number=10, labels=["factory:review"], branch="owner/hand-made", body="no mark")
				self.waiting("review", (20, 2, priority))
				self.assertEqual(first, self.next_pr("review")[1])

	def test_the_priority_of_an_issue_someone_else_filed_counts(self):
		self.waiting("review", (10, 1, ""), (20, 2, "priority:high"))
		self.gh.items[2]["user"] = "stranger"
		self.assertEqual("20", self.next_pr("review")[1])

	def test_issues_that_cannot_be_read_stop_nothing_and_leave_the_oldest_first(self):
		self.waiting("review", (10, 1, ""), (20, 2, "priority:high"))
		self.gh.fail("GET", "/issues")
		self.assertEqual((0, "10"), self.next_pr("review"))

	def test_issues_that_cannot_be_understood_leave_the_oldest_first_and_one_line_in_the_run_log(self):
		for stage, station in (("review", "reviewer"), ("qa", "qa")):
			for how in (not_json, no_user, cut_off):
				with self.subTest(stage=stage, how=how.__name__):
					self.rig.reset()
					self.gh = self.rig.gh
					self.waiting(stage, (10, 1, ""), (20, 2, "priority:high"))
					self.gh.spoil("GET", "issues", how)
					self.assertEqual((0, "10"), self.next_pr(stage))
					(line,) = self.rig.runs()
					self.assertEqual((station, "-", "priority-error"), (line["station"], line["ref"], line["result"]))
					self.assertIn("GET repos/acme/app/issues?", line["note"])

	def test_priorities_that_can_be_read_leave_no_line_in_the_run_log(self):
		self.waiting("review", (10, 1, ""), (20, 2, "priority:high"))
		self.next_pr("review")
		self.assertEqual([], self.rig.runs())

	def test_the_issues_are_read_in_one_query_whatever_the_number_of_prs(self):
		self.waiting("review", (10, 1, ""), (20, 2, "priority:high"), (30, 3, "priority:low"))
		self.next_pr("review")
		self.assertEqual(1, len(self.gh.called("GET", "/issues")))

	def test_a_single_waiting_pr_needs_no_issue_read(self):
		self.waiting("review", (10, 1, "priority:high"))
		self.assertEqual("10", self.next_pr("review")[1])
		self.assertEqual([], self.gh.called("GET", "/issues"))

	def test_the_pr_lent_the_mouse_still_comes_first_in_qa(self):
		self.waiting("qa", (10, 1, ""), flags=("qa:mouse-ok",))
		self.waiting("qa", (20, 2, "priority:high"))
		self.assertEqual("10", self.next_pr("qa")[1])

	def test_a_closed_pr_is_not_taken(self):
		self.gh.add_pr(number=4, labels=["factory:approved"], state="closed")
		self.assertEqual(1, self.next_pr("approved")[0])

	def test_a_size_other_than_S_or_M_stops(self):
		with self.assertRaises(Die):
			self.next_pr("qa", "L")

	def test_a_wrong_command_line_is_a_usage_error(self):
		for args in ([], ["qa", "S", "x"]):
			with self.assertRaises(Usage):
				self.next_pr(*args)


if __name__ == "__main__":
	unittest.main()
