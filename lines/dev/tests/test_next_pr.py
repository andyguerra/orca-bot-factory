"""next-pr (the Reviewer's, QA's and the Shipper's picker) over the GitHub fake. The QA picker checks come from
the old mouse-test.sh; the mouse lock itself is tested in test_mouse.py."""
from __future__ import annotations

import contextlib
import io
import unittest

from factory import host
from factory.errors import Die, Usage
from fakegithub import Rig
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
