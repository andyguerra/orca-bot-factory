"""#68: a run's Orca workspace shows its work: `<Bot> · #<n> <title>`, the issue and PR links and the board status, set by
claim, open-pr and next-pr against the fake Orca. Outside a run's own workspace nothing is set, and a refused set only warns."""
from __future__ import annotations

import contextlib
import dataclasses
import io
import unittest
from unittest import mock

from fakes import FakeOrca
from line import claim, next_pr, open_pr, ws
from linerig import BuilderRig

TITLE = "Show what each bot run is doing on its Orca workspace"


class WorkspaceLabelTest(unittest.TestCase):
	@classmethod
	def setUpClass(cls):
		cls.rig = BuilderRig()

	@classmethod
	def tearDownClass(cls):
		cls.rig.close()

	def setUp(self):
		self.rig.reset()
		self.gh = self.rig.gh
		self.orca = FakeOrca()
		patch = mock.patch.object(ws, "Orca", lambda: self.orca)
		patch.start()
		self.addCleanup(patch.stop)
		self.run_dir = self.rig.repo.tmp / "bot-builder-opus-20261215T120000"
		self.ctx = dataclasses.replace(self.rig.ctx, repo_root=self.run_dir)

	def claim(self, ctx=None) -> str:
		self.gh.add_issue(number=12, title=TITLE, labels=["factory:ready", "builder:opus"])
		out = io.StringIO()
		with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
			self.assertEqual(0, claim.run(ctx or self.ctx, self.rig.tracker, self.rig.forge, ["opus"]))
		return out.getvalue()

	def test_a_claimed_build_run_shows_its_bot_issue_and_in_progress(self):
		self.claim()
		self.assertEqual([{"path": self.run_dir.as_posix(), "name": "Dinesh · #12 Show what each bot run is doing on its…",
			"issue": "12", "pr": "", "status": "in-progress"}], self.orca.labels)

	def test_open_pr_adds_the_pr_and_in_review(self):
		self.rig.fresh_branch("factory/7-add-thing")
		sha = self.rig.commit()
		self.gh.add_issue(number=7, title="Add the thing", labels=["factory:building", "builder:opus", "size:S"])
		self.gh.add_status(sha, "success")
		(self.rig.ctx.state_dir / "summary-7.md").write_text("Adds it.\n\nNeeds: tests → by hand\n", encoding="utf-8")
		pr = open_pr.open_pr(self.ctx, self.rig.tracker, self.rig.forge, "7", "factory/7-add-thing", sha)
		self.assertEqual([{"path": self.run_dir.as_posix(), "name": "Dinesh · #7 Add the thing", "issue": "7", "pr": pr,
			"status": "in-review"}], self.orca.labels)

	def test_a_reviewer_run_shows_the_pr_it_picked(self):
		self.gh.add_pr(number=5, title="Fix it", labels=["factory:review"], body="Closes #4\n\n<!-- factory:item=4 -->")
		ctx = dataclasses.replace(self.ctx, repo_root=self.rig.repo.tmp / "bot-reviewer-20261215T120000")
		with contextlib.redirect_stdout(io.StringIO()):
			self.assertEqual(0, next_pr.run(ctx, self.rig.tracker, self.rig.forge, ["review"]))
		self.assertEqual([("Gilfoyle · #4 Fix it", "4", "5", "in-review")],
			[(x["name"], x["issue"], x["pr"], x["status"]) for x in self.orca.labels])

	def test_a_refused_set_only_warns_in_the_run_log(self):
		self.orca.fail_set = "unknown workspace status"
		self.assertIn("ISSUE=12", self.claim())
		self.assertEqual([("builder-opus", "-", "ws-warning", "#12: unknown workspace status")],
			[(x["station"], x["ref"], x["result"], x["note"]) for x in self.rig.runs() if x["result"] == "ws-warning"])

	def test_an_orca_that_cannot_run_only_warns(self):
		with mock.patch.object(ws, "Orca", side_effect=OSError("no orca")):
			self.assertIn("ISSUE=12", self.claim())
		self.assertEqual(["#12: OSError: no orca"], [x["note"] for x in self.rig.runs() if x["result"] == "ws-warning"])

	def test_outside_a_run_workspace_nothing_is_set(self):
		"""A precheck or a person in the main checkout: the same commands leave Orca alone."""
		self.claim(self.rig.ctx)
		self.assertEqual([], self.orca.events)


if __name__ == "__main__":
	unittest.main()
