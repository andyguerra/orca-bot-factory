"""next-pr (the Reviewer's, QA's and the Shipper's picker) over the GitHub fake. The QA picker checks come from
the old mouse-test.sh; the mouse lock itself is tested in test_mouse.py."""
from __future__ import annotations

import contextlib
import io
import unittest

from factory.errors import Die, Usage
from fakegithub import Rig
from test_ship import History
from factory.ports import verdicts_in
from line import has_medic, next_pr


class PickerCase(unittest.TestCase):
	@classmethod
	def setUpClass(cls):
		cls.rig = Rig()

	@classmethod
	def tearDownClass(cls):
		cls.rig.close()

	def setUp(self):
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


class NextPrTest(PickerCase):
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


class ConflictCheckTest(PickerCase):
	"""The early check (#169): before review or QA takes a PR, one that conflicts with main goes to the Medic, with no model."""

	def setUp(self):
		super().setUp()
		(self.rig.ctx.state_dir / "medic-last").unlink(missing_ok=True)

	def conflict_marks(self, n: int) -> list:
		return [v for v in verdicts_in(self.rig.forge.comments(str(n))) if v.result == "conflict"]

	def test_the_conflicting_pr_goes_to_the_medic_and_the_station_takes_the_next(self):
		for stage in ("review", "qa"):
			with self.subTest(stage):
				self.rig.reset()
				self.gh = self.rig.gh
				self.gh.add_pr(number=1, labels=[f"factory:{stage}"], mergeable=False)
				self.pr(2, f"factory:{stage}")
				self.assertEqual((0, "2"), self.next_pr(stage))
				self.assertEqual({"factory:needs-human"}, self.gh.labels(1))
				self.assertEqual([(stage, self.gh.items[1]["head_sha"])], [(v.station, v.sha) for v in self.conflict_marks(1)])
				self.assertEqual(["blocked:merge"], [r["result"] for r in self.rig.runs()])
				self.assertEqual(0, has_medic.run(self.rig.ctx, []))
				self.assertEqual([], self.rig.alerts)

	def test_a_conflicting_pr_behind_the_one_taken_goes_too(self):
		self.pr(1, "factory:review")
		self.gh.add_pr(number=2, labels=["factory:review"], mergeable=False)
		self.assertEqual((0, "1"), self.next_pr("review"))
		self.assertEqual({"factory:needs-human"}, self.gh.labels(2))

	def test_the_comment_names_the_conflicting_files(self):
		"""Real repository: base M0, the PR's commit P edits a.txt and adds c.txt, the base moves to M1 with its own a.txt."""
		h = History()
		m0 = h.commit("main", "M0", {"a.txt": "0\n", "b.txt": "0\n"})
		p = h.commit("pr", "P", {"a.txt": "p\n", "c.txt": "c\n"}, m0)
		h.commit("main", "M1", {"a.txt": "1\n"}, m0)
		sha = h.write(self.rig.repo.root)
		self.gh.add_pr(number=1, labels=["factory:review"], sha=sha[p], mergeable=False)
		self.next_pr("review")
		(comment,) = self.gh.comments(1)
		self.assertIn("Conflicting files:\n- `a.txt`", comment)
		self.assertNotIn("c.txt", comment)

	def test_with_only_conflicting_prs_there_is_no_work(self):
		self.gh.add_pr(number=1, labels=["factory:review"], mergeable=False)
		self.assertEqual((1, ""), self.next_pr("review"))

	def test_unknown_or_unreadable_moves_nothing(self):
		self.gh.add_pr(number=1, labels=["factory:review"], mergeable=None)
		self.assertEqual((0, "1"), self.next_pr("review"))
		self.assertEqual(({"factory:review"}, [], []), (self.gh.labels(1), self.gh.comments(1), self.rig.runs()))
		self.rig.reset()
		self.gh = self.rig.gh
		self.gh.add_pr(number=1, labels=["factory:review"], mergeable=False)
		self.gh.fail("GET", "/pulls/1")
		self.assertEqual((0, "1"), self.next_pr("review"))
		self.assertEqual({"factory:review"}, self.gh.labels(1))
		self.assertEqual([], self.gh.comments(1))
		self.assertEqual([], self.rig.runs())

	def test_a_second_check_at_the_same_head_writes_nothing_new(self):
		self.gh.add_pr(number=1, labels=["factory:review"], mergeable=False)
		self.next_pr("review")
		self.next_pr("review")
		self.gh.items[1]["labels"] = ["factory:review"]  # put back at review by hand, the conflict still there
		self.assertEqual((1, ""), self.next_pr("review"))
		self.assertEqual({"factory:needs-human"}, self.gh.labels(1))
		self.assertEqual(1, len(self.gh.comments(1)))
		self.assertEqual(1, len(self.rig.runs()))

	def test_other_stages_are_not_checked(self):
		self.gh.add_pr(number=1, labels=["factory:approved"], mergeable=False)
		self.assertEqual((0, "1"), self.next_pr("approved"))
		self.assertEqual([], self.gh.comments(1))


if __name__ == "__main__":
	unittest.main()
