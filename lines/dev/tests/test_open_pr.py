"""open-pr (the builder opens the PR once the gate is green on HEAD) over the GitHub fake and a real checkout with an origin.
The old open-pr.sh had no test; these cover what it did."""
from __future__ import annotations

import contextlib
import io
import unittest
from unittest import mock

from factory.errors import Die, Usage
from line import open_pr, worktree
from linerig import BuilderRig


class OpenPrTest(unittest.TestCase):
	@classmethod
	def setUpClass(cls):
		cls.rig = BuilderRig()

	@classmethod
	def tearDownClass(cls):
		cls.rig.close()

	def setUp(self):
		self.rig.reset()
		self.gh = self.rig.gh
		(self.rig.ctx.state_dir / "summary-7.md").unlink(missing_ok=True)
		self.rig.fresh_branch("factory/7-add-thing")
		self.sha = self.rig.commit()
		self.gh.add_issue(number=7, title="Add the thing", labels=["factory:building", "builder:sonnet", "size:S"])
		self.gh.add_status(self.sha, "success")

	def open(self, item: str = "7") -> str:
		return open_pr.open_pr(self.rig.ctx, self.rig.tracker, self.rig.forge, item, self.rig.root)

	def summary(self, text: str) -> None:
		(self.rig.ctx.state_dir / "summary-7.md").write_text(text, encoding="utf-8", newline="\n")

	def test_the_PR_is_opened_for_the_branch_against_the_base(self):
		self.summary("Adds the thing.\n\nIt does X.\n")
		self.assertEqual("8", self.open())
		pr = self.gh.items[8]
		self.assertEqual(("Add the thing", "factory/7-add-thing", "main"), (pr["title"], pr["head_ref"], pr["base"]))

	def test_the_body_has_the_summary_the_gate_footer_and_names_the_item(self):
		self.summary("Adds the thing.\n\nIt does X.\n")
		self.open()
		self.assertEqual(f"Closes #7\n\nAdds the thing.\n\nIt does X.\n\n---\nBuilder·sonnet · gate `factory/checks` green on {self.sha[:12]}"
			"\n\n<!-- factory:item=7 -->", self.gh.items[8]["body"])

	def test_without_a_summary_the_body_says_so(self):
		self.open()
		self.assertIn("(the Builder wrote no summary)", self.gh.items[8]["body"])

	def test_the_PR_and_the_item_go_to_review_and_the_PR_carries_the_lane_and_size(self):
		self.open()
		self.assertEqual({"factory:review", "builder:sonnet", "size:S"}, self.gh.labels(8))
		self.assertEqual({"factory:review", "builder:sonnet", "size:S"}, self.gh.labels(7))

	def test_the_lane_is_opus_when_the_item_names_none(self):
		self.gh.items[7]["labels"] = ["factory:building"]
		self.open()
		self.assertEqual({"factory:review", "builder:opus"}, self.gh.labels(8))
		self.assertIn("Builder·opus", self.gh.items[8]["body"])

	def test_the_run_log_says_opened(self):
		self.open()
		(line,) = [r for r in self.rig.runs() if r["result"] == "opened"]
		self.assertEqual(("builder-sonnet", "pr#8", "review"), (line["station"], line["ref"], line["place"]))

	def test_a_PR_already_open_for_the_branch_is_sent_back_to_review_not_opened_again(self):
		self.gh.add_pr(number=8, branch="factory/7-add-thing", labels=["factory:rework", "builder:sonnet"], body="Closes #7")
		self.assertEqual("8", self.open())
		self.assertEqual({"factory:review", "builder:sonnet", "size:S"}, self.gh.labels(8))
		self.assertEqual([], self.gh.called("POST", "pulls"))
		self.assertEqual(1, sum(it["pr"] for it in self.gh.items.values()))

	def test_no_green_status_no_PR(self):
		for state in (None, "pending", "failure"):
			with self.subTest(state=state):
				self.rig.reset()
				self.gh.add_issue(number=7, labels=["factory:building", "builder:sonnet"])
				if state:
					self.gh.add_status(self.sha, state)
				with self.assertRaises(Die) as caught:
					self.open()
				self.assertEqual(f"gate not green on {self.sha}; run factory gate", str(caught.exception))
				self.assertEqual({"factory:building", "builder:sonnet"}, self.gh.labels(7))
				self.assertEqual([], self.gh.called("POST"))

	def test_a_green_status_on_an_older_commit_is_not_enough(self):
		self.rig.commit("more.txt", "more\n")
		with self.assertRaises(Die):
			self.open()
		self.assertEqual([], self.gh.called("POST"))

	def test_run_prints_the_PR_line(self):
		out = io.StringIO()
		with mock.patch.object(worktree, "top", return_value=self.rig.root), contextlib.redirect_stdout(out):
			rc = open_pr.run(self.rig.ctx, self.rig.tracker, self.rig.forge, ["7"])
		self.assertEqual((0, "PR=8\n"), (rc, out.getvalue()))

	def test_a_wrong_command_line_is_a_usage_error(self):
		for args in ([], ["7", "8"], [""]):
			with self.assertRaises(Usage):
				open_pr.run(self.rig.ctx, self.rig.tracker, self.rig.forge, args)


if __name__ == "__main__":
	unittest.main()
