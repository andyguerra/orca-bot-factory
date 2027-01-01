"""#68: a run's Orca workspace shows its work: `<Bot> · #<n> <title>`, links to the issue and the PR by full web address, and the
board status, set by claim, open-pr and next-pr against the fake Orca. Outside a run's own workspace nothing is set, and
whatever fails only warns."""
from __future__ import annotations

import contextlib
import dataclasses
import io
import shutil
import unittest
from datetime import datetime
from unittest import mock

from factory import stations
from fakes import FakeOrca
from line import claim, next_pr, open_pr, worktree, ws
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
		self.web = f"https://github.com/{self.gh.repo}"
		self.orca = FakeOrca()
		patch = mock.patch.object(ws, "Orca", lambda: self.orca)
		patch.start()
		self.addCleanup(patch.stop)
		self.ctx = self.run_of("builder-opus")
		self.path = self.ctx.repo_root.as_posix()

	def run_of(self, station: str):
		"""The context of a command run inside `station`'s workspace."""
		folder = stations.run_name(station, datetime(2026, 12, 15, 12, 0, 0))
		return dataclasses.replace(self.rig.ctx, repo_root=self.rig.repo.tmp / folder)

	def claim(self, ctx=None) -> str:
		self.gh.add_issue(number=12, title=TITLE, labels=["factory:ready", "builder:opus"])
		out = io.StringIO()
		with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
			self.assertEqual(0, claim.run(ctx or self.ctx, self.rig.tracker, self.rig.forge, ["opus"]))
		return out.getvalue()

	def next_pr(self, station: str, stage: str) -> None:
		with contextlib.redirect_stdout(io.StringIO()):
			self.assertEqual(0, next_pr.run(self.run_of(station), self.rig.tracker, self.rig.forge, [stage]))

	def warnings(self) -> list[tuple[str, str, str]]:
		return [(x["station"], x["ref"], x["note"]) for x in self.rig.runs() if x["result"] == "ws-warning"]

	def test_the_bot_is_the_one_of_the_PCs_table(self):
		entry = self.rig.repo.add_entry(stations="b\tMonica\tB\topus:opus\thigh\t0 8 * * *\t10\t-\tbuilder-opus\t-\n")
		self.addCleanup(shutil.rmtree, entry)
		self.assertEqual(("Dinesh", "Monica"), (ws._bot(self.ctx, "builder-opus"), ws._bot(self.rig.repo.ctx(), "builder-opus")))

	def test_a_claimed_build_run_shows_its_bot_issue_and_in_progress(self):
		self.claim()
		self.assertEqual([{"path": self.path, "name": "Dinesh · #12 Show what each bot run is doing on its…",
			"status": "in-progress"}], self.orca.labels)
		self.assertEqual([(self.path, [f"{self.web}/issues/12"])], self.orca.references)

	def test_open_pr_adds_the_pr_and_in_review(self):
		self.rig.fresh_branch("factory/7-add-thing")
		sha = self.rig.commit()
		self.gh.add_issue(number=7, title="Add the thing", labels=["factory:building", "builder:opus", "size:S"])
		self.gh.add_status(sha, "success")
		(self.rig.ctx.state_dir / "summary-7.md").write_text("Adds it.\n\nNeeds: tests → by hand\nChecked: nothing found\n", encoding="utf-8")
		out = io.StringIO()
		with mock.patch.object(worktree, "top", return_value=self.rig.root), contextlib.redirect_stdout(out):
			self.assertEqual(0, open_pr.run(self.ctx, self.rig.tracker, self.rig.forge, ["7"]))
		pr = out.getvalue().strip().removeprefix("PR=")
		self.assertEqual([{"path": self.path, "name": "Dinesh · #7 Add the thing", "status": "in-review"}], self.orca.labels)
		self.assertEqual([(self.path, [f"{self.web}/issues/7", f"{self.web}/pull/{pr}"])], self.orca.references)

	def test_a_reviewer_run_shows_the_pr_it_picked(self):
		self.gh.add_issue(number=4, title="Fix it")
		self.gh.add_pr(number=5, title="Fix it", labels=["factory:review"], branch="factory/4-fix-it", body="Closes #4\n\n<!-- factory:item=4 -->")
		self.next_pr("reviewer", "review")
		self.assertEqual([("Gilfoyle · #4 Fix it", "in-review")], [(x["name"], x["status"]) for x in self.orca.labels])
		self.assertEqual([[f"{self.web}/issues/4", f"{self.web}/pull/5"]], [urls for _, urls in self.orca.references])

	def test_the_picked_prs_item_is_its_branchs_not_its_marks(self):
		self.gh.add_issue(number=3, title="Another")
		self.gh.add_issue(number=4, title="Fix it")
		self.gh.add_pr(number=5, title="Fix it", labels=["factory:review"], branch="factory/4-fix-it", body="<!-- factory:item=3 -->")
		self.next_pr("reviewer", "review")
		self.assertEqual(["Gilfoyle · #4 Fix it"], [x["name"] for x in self.orca.labels])

	def test_a_pr_without_an_item_is_named_after_itself(self):
		self.gh.add_pr(number=5, title="Fix it", labels=["factory:qa"], branch="fix-it", body="No item.")
		self.next_pr("qa", "qa")
		self.assertEqual(["Big Head · PR #5 Fix it"], [x["name"] for x in self.orca.labels])
		self.assertEqual([[f"{self.web}/pull/5"]], [urls for _, urls in self.orca.references])

	def test_a_run_that_only_looks_at_another_stations_queue_keeps_its_label(self):
		self.gh.add_pr(number=5, title="Fix it", labels=["factory:review"], body="No item.")
		self.next_pr("medic", "review")
		self.assertEqual([], self.orca.events)

	def test_a_refused_set_only_warns_and_the_links_are_still_added(self):
		self.orca.fail_set = "unknown workspace status"
		self.assertIn("ISSUE=12", self.claim())
		self.assertEqual([("builder-opus", "-", "#12: orca worktree set: unknown workspace status")], self.warnings())
		self.assertEqual(1, len(self.orca.references))

	def test_a_refused_reference_add_only_warns(self):
		self.orca.fail_reference = "selector_not_found"
		self.assertIn("ISSUE=12", self.claim())
		self.assertEqual([("builder-opus", "-", "#12: orca reference add: selector_not_found")], self.warnings())
		self.assertEqual(1, len(self.orca.labels))

	def test_an_orca_that_cannot_run_only_warns(self):
		with mock.patch.object(ws, "Orca", side_effect=OSError("no orca")):
			self.assertIn("ISSUE=12", self.claim())
		self.assertEqual([("builder-opus", "-", "#12: OSError: no orca")], self.warnings())

	def test_outside_a_run_workspace_nothing_is_set(self):
		"""A precheck or a person in the main checkout: the same commands leave Orca alone."""
		self.claim(self.rig.ctx)
		self.assertEqual([], self.orca.events)


if __name__ == "__main__":
	unittest.main()
