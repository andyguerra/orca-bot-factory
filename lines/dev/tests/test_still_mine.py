"""still-mine (the Review and QA stations' stale-run guard), over the GitHub fake.
Ported from the old still-mine-test.sh; each test names its check."""
from __future__ import annotations

import contextlib
import io
import unittest

from factory import host, lease
from factory.errors import Die, Usage
from fakegithub import Rig
from line import mouse, still_mine
from linerig import as_run, in_chat


class StillMineTest(unittest.TestCase):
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
		self.ctx = as_run(self.rig.ctx)

	def run_cmd(self, *args: str):
		"""(exit code or the Die it raised, stdout, stderr)"""
		out, err = io.StringIO(), io.StringIO()
		with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
			try:
				rc = still_mine.run(self.ctx, self.rig.tracker, self.rig.forge, list(args))
			except Die as e:
				rc = e
		return rc, out.getvalue(), err.getvalue()

	def stale_lines(self):
		return [r for r in self.rig.runs() if r["result"] == "stale"]

	def test_K1_still_in_review_exits_0(self):
		"""K1 still in review: exits 0"""
		self.gh.add_pr(number=7, labels=["factory:review", "size:S"])
		self.assertEqual(0, self.run_cmd("7", "review", "review")[0])

	def test_K1_silent(self):
		"""K1 silent"""
		self.gh.add_pr(number=7, labels=["factory:review", "size:S"])
		rc, out, err = self.run_cmd("7", "review", "review")
		self.assertEqual(("", ""), (out, err))

	def test_K1_no_log(self):
		"""K1 no log"""
		self.gh.add_pr(number=7, labels=["factory:review", "size:S"])
		self.run_cmd("7", "review", "review")
		self.assertEqual([], self.rig.runs())

	def test_K2_moved_to_qa_exits_1(self):
		"""K2 moved to qa: exits 1"""
		self.gh.add_pr(number=7, labels=["factory:qa", "size:S"])
		rc = self.run_cmd("7", "review", "review")[0]
		self.assertIsInstance(rc, Die)  # cli.main turns a Die into exit 1

	def test_K2_logs_stale_before_a_heavy_step(self):
		"""K2 logs stale before a heavy step"""
		self.gh.add_pr(number=7, labels=["factory:qa", "size:S"])
		self.run_cmd("7", "review", "review")
		(line,) = self.stale_lines()
		self.assertEqual(("review", "pr#7"), (line["station"], line["ref"]))
		self.assertIn("before a heavy step", line["note"])

	def test_K2_prints_why(self):
		"""K2 prints why"""
		self.gh.add_pr(number=7, labels=["factory:qa", "size:S"])
		rc = self.run_cmd("7", "review", "review")[0]
		self.assertIn("no longer review", str(rc))

	def test_a_mouse_loan_not_yet_claimed_counts_as_qa(self):
		self.gh.add_pr(number=7, labels=["factory:needs-human", "qa:needs-mouse", "qa:mouse-ok"])
		self.assertEqual(0, self.run_cmd("7", "qa", "qa")[0])

	def test_a_mouse_loan_claimed_by_this_run_counts_as_qa(self):
		self.gh.add_pr(number=7, labels=["factory:needs-human", "qa:needs-mouse", "qa:mouse-ok"])
		mouse.claim(self.ctx, self.rig.forge, "7")
		self.assertEqual(0, self.run_cmd("7", "qa", "qa")[0])
		self.assertTrue(mouse.holds(self.ctx, "7"))

	def claimed_then_moved(self) -> None:
		self.gh.add_pr(number=7, labels=["factory:needs-human", "qa:needs-mouse", "qa:mouse-ok"])
		mouse.claim(self.ctx, self.rig.forge, "7")
		self.gh.items[7]["labels"] = ["factory:rework"]

	def test_a_run_told_to_stop_gives_the_mouse_back(self):
		self.claimed_then_moved()
		self.assertIsInstance(self.run_cmd("7", "qa", "qa")[0], Die)
		self.assertIsNone(mouse.holder(self.ctx))

	def test_another_run_told_to_stop_leaves_the_lock(self):
		self.claimed_then_moved()
		holder, self.ctx = self.ctx, as_run(self.rig.ctx, "bot-qa-20260101T090000")
		self.assertIsInstance(self.run_cmd("7", "qa", "qa")[0], Die)
		self.assertTrue(mouse.holds(holder, "7"))

	def test_a_stage_that_cannot_be_read_leaves_the_lock(self):
		self.claimed_then_moved()
		self.gh.signed_out = True
		self.assertEqual(2, self.run_cmd("7", "qa", "qa")[0])
		self.assertTrue(mouse.holds(self.ctx, "7"))

	def test_a_loan_claimed_by_another_run_is_stale(self):
		self.gh.add_pr(number=7, labels=["factory:needs-human", "qa:needs-mouse", "qa:mouse-ok"])
		mouse.claim(as_run(self.rig.ctx, "bot-qa-20260101T090000"), self.rig.forge, "7")
		self.assertIsInstance(self.run_cmd("7", "qa", "qa")[0], Die)

	def test_needs_human_without_the_mark_is_stale_for_qa(self):
		self.gh.add_pr(number=7, labels=["factory:needs-human", "qa:mouse-ok"])
		self.assertIsInstance(self.run_cmd("7", "qa", "qa")[0], Die)

	def test_a_lock_for_another_PR_is_stale_for_qa(self):
		self.gh.add_pr(number=7, labels=["factory:needs-human", "qa:needs-mouse"])
		lock = mouse.lock_dir(self.rig.ctx)
		lock.mkdir()
		(lock / "owner").write_text("pr#8 2026-01-01T00:00:00Z\n", encoding="utf-8")
		self.assertIsInstance(self.run_cmd("7", "qa", "qa")[0], Die)

	def test_a_run_whose_station_was_given_to_another_run_is_told_to_stop(self):
		self.gh.add_pr(number=7, labels=["factory:qa", "qa:mouse-ok"])
		mouse.claim(self.ctx, self.rig.forge, "7")
		self.addCleanup(host.remove_tree, self.rig.ctx.state_dir / "nhip")
		lease.write(self.ctx.state_dir, "qa", 2000, 2000, "auto-2", "codex")
		lease.record_chat(self.ctx.state_dir, "old", "qa:1000")
		lease.record_chat(self.ctx.state_dir, "new", "qa:2000")
		with in_chat("new"):
			self.assertEqual(0, self.run_cmd("7", "qa", "qa")[0])
		with in_chat("old"):
			rc = self.run_cmd("7", "qa", "qa")[0]
		self.assertIsInstance(rc, Die)
		self.assertIn("NO_REPLY", str(rc))
		self.assertIsNone(mouse.holder(self.ctx))
		self.assertEqual([("qa", "pr#7", "lease-lost")],
			[(r["station"], r["ref"], r["result"]) for r in self.rig.runs() if r["station"] == "qa"])

	def test_K4_no_stage_exits_1(self):
		"""K4 no stage: exits 1"""
		self.gh.add_pr(number=7, labels=["size:S"])
		self.assertIsInstance(self.run_cmd("7", "qa", "qa")[0], Die)

	def test_K4_reason_no_stage(self):
		"""K4 reason no stage"""
		self.gh.add_pr(number=7, labels=["size:S"])
		self.assertIn("no stage", str(self.run_cmd("7", "qa", "qa")[0]))

	def test_K5_gh_fails_exits_2(self):
		"""K5 gh fails: exits 2"""
		self.gh.add_pr(number=7, labels=["factory:review"])
		self.gh.signed_out = True
		self.assertEqual(2, self.run_cmd("7", "review", "review")[0])

	def test_K5_reports_could_not_read_the_stage(self):
		"""K5 reports could not read the stage"""
		self.gh.add_pr(number=7, labels=["factory:review"])
		self.gh.signed_out = True
		self.assertIn("could not read the stage", self.run_cmd("7", "review", "review")[2])

	def test_K5_no_log(self):
		"""K5 no log"""
		self.gh.add_pr(number=7, labels=["factory:review"])
		self.gh.signed_out = True
		self.run_cmd("7", "review", "review")
		self.assertEqual([], self.rig.runs())

	def test_a_missing_pr_is_unreadable_not_stale(self):
		self.assertEqual(2, self.run_cmd("99", "review", "review")[0])
		self.assertEqual([], self.rig.runs())

	def test_a_wrong_command_line_is_a_usage_error(self):
		for args in ([], ["7", "review"], ["7", "review", "review", "x"]):
			with self.assertRaises(Usage):
				still_mine.run(self.rig.ctx, self.rig.tracker, self.rig.forge, args)


if __name__ == "__main__":
	unittest.main()
