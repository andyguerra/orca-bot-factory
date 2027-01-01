"""escalate (work stuck at builder:sonnet moves to builder:opus, once) over the GitHub fake and a real checkout with an origin.
The old escalate.sh had no test of its own."""
from __future__ import annotations

import contextlib
import io
import unittest
from unittest import mock

from factory.errors import Die, Usage
from line import escalate, gate, gitleaks, worktree
from linerig import BuilderRig
from test_gate import REAL_KEY, fake_gitleaks, real_gitleaks

WHY = "gate failed twice: boom"


class EscalateTest(unittest.TestCase):
	@classmethod
	def setUpClass(cls):
		cls.rig = BuilderRig()

	@classmethod
	def tearDownClass(cls):
		cls.rig.close()

	def setUp(self):
		self.rig.reset()
		self.gh = self.rig.gh
		self.rig.fresh_branch("factory/7-add-thing", pushed=True)
		self.gh.add_issue(number=7, title="Add the thing", labels=["factory:building", "builder:sonnet", "size:M"])
		self.use_gitleaks(fake_gitleaks(self.rig.repo.tmp / "fakebin", 0))

	def use_gitleaks(self, binary: str | None) -> None:
		patch = mock.patch.object(gitleaks, "find", return_value=binary)
		patch.start()
		self.addCleanup(patch.stop)

	def assert_stops_and_changes_nothing(self, verdict: str) -> None:
		out = io.StringIO()
		with self.assertRaises(Die) as caught, contextlib.redirect_stdout(out):
			self.escalate()
		self.assertIn(f"{verdict} (not pushed) LOG=", out.getvalue())
		self.assertIn("nothing was pushed or changed", str(caught.exception))
		self.assertNotIn(REAL_KEY, out.getvalue() + str(caught.exception))
		self.assertFalse(self.rig.remote_has("factory/7-add-thing"))
		self.assertEqual({"factory:building", "builder:sonnet", "size:M"}, self.gh.labels(7))
		self.assertEqual([], self.gh.called("POST") + self.gh.called("PATCH") + self.gh.called("DELETE") + self.gh.called("PUT"))
		self.assertEqual([], [r for r in self.rig.runs() if r["result"] == "escalated"])

	def escalate(self, pr: str = "", repo="default") -> str:
		return escalate.escalate(self.rig.ctx, self.rig.tracker, self.rig.forge, "7", WHY, pr, self.rig.root if repo == "default" else repo)

	def sent_to_opus(self, n: int, stage: str, size: bool = True) -> None:
		want = {f"factory:{stage}", "builder:opus", "routed:escalated"} | ({"size:M"} if size else set())
		self.assertEqual(want, self.gh.labels(n))

	def test_a_PR_goes_to_rework_for_opus_and_the_item_back_to_building(self):
		self.gh.add_pr(number=8, labels=["factory:review", "builder:sonnet"], branch="factory/7-add-thing", body="Closes #7")
		self.assertEqual("8", self.escalate("8"))
		self.sent_to_opus(8, "rework")
		self.sent_to_opus(7, "building")

	def test_the_item_gets_a_comment_and_the_run_log_a_line(self):
		self.gh.add_pr(number=8, labels=["factory:review", "builder:sonnet"], branch="factory/7-add-thing", body="Closes #7")
		self.escalate("8")
		self.assertEqual([f"⬆️ Escalated from Builder Sonnet to Builder Opus: {WHY}"], self.gh.comments(7))
		(line,) = [r for r in self.rig.runs() if r["result"] == "escalated"]
		self.assertEqual(("builder-sonnet", "issue#7", WHY, "handed-off"), (line["station"], line["ref"], line["note"], line["outcome"]))

	def test_run_prints_what_happened(self):
		self.gh.add_pr(number=8, labels=["factory:review", "builder:sonnet"], branch="factory/7-add-thing", body="Closes #7")
		out = io.StringIO()
		with contextlib.redirect_stdout(out):
			rc = escalate.run(self.rig.ctx, self.rig.tracker, self.rig.forge, ["7", WHY, "8"])
		self.assertEqual((0, "pushed nothing: the pull request was named, not the branch\nESCALATED issue=7 pr=8\n"), (rc, out.getvalue()))

	def test_already_opus_there_is_no_higher_tier(self):
		self.gh.items[7]["labels"] = ["factory:building", "builder:opus"]
		with self.assertRaises(Die) as caught:
			self.escalate()
		self.assertEqual("issue 7 is already builder:opus, no higher tier", str(caught.exception))
		self.assertEqual({"factory:building", "builder:opus"}, self.gh.labels(7))
		self.assertEqual([], self.gh.called("POST"))
		self.assertEqual([], self.rig.runs())

	def test_an_item_with_no_lane_is_opus_already(self):
		self.gh.items[7]["labels"] = ["factory:building"]
		with self.assertRaises(Die):
			self.escalate()

	def test_a_branch_with_commits_and_no_PR_gets_one_for_opus(self):
		self.rig.commit()
		pr = self.escalate()
		self.assertEqual("8", pr)
		self.assertTrue(self.rig.remote_has("factory/7-add-thing"))
		made = self.gh.items[8]
		self.assertEqual(("Add the thing", "factory/7-add-thing", "main"), (made["title"], made["head_ref"], made["base"]))
		self.assertEqual("Closes #7\n\nBuilder Sonnet did not finish (gate failed twice: boom); Opus continues on this branch."
			"\n\n<!-- factory:item=7 -->", made["body"])
		self.sent_to_opus(8, "rework")
		self.sent_to_opus(7, "building")

	def test_a_branch_with_a_PR_open_uses_it(self):
		self.rig.commit()
		self.gh.add_pr(number=8, labels=["factory:building", "builder:sonnet"], branch="factory/7-add-thing", body="Closes #7")
		self.assertEqual("8", self.escalate())
		self.assertEqual([], self.gh.called("POST", "pulls"))
		self.sent_to_opus(8, "rework")

	def pushed_PR(self) -> str:
		"""An open PR whose branch on origin has one commit; returns that commit."""
		first = self.rig.commit("first.txt", "first\n", "first")
		self.rig.git("push", "-q", "origin", "HEAD")
		self.gh.add_pr(number=8, labels=["factory:building", "builder:sonnet"], branch="factory/7-add-thing", body="Closes #7")
		return first

	def on_origin(self) -> str:
		return self.rig.git("ls-remote", "origin", "refs/heads/factory/7-add-thing").split()[0]

	def test_an_open_PR_gets_the_commits_only_this_computer_has(self):
		self.pushed_PR()
		self.rig.commit("second.txt", "second\n", "second")
		last = self.rig.commit("third.txt", "third\n", "third")
		self.assertEqual("8", self.escalate())
		self.assertEqual(last, self.on_origin())
		self.sent_to_opus(8, "rework")

	def test_an_open_PR_s_branch_the_scan_refuses_changes_nothing(self):
		first = self.pushed_PR()
		self.rig.commit("second.txt", "second\n", "second")
		self.use_gitleaks(None)
		with self.assertRaisesRegex(Die, "nothing was pushed or changed"), contextlib.redirect_stdout(io.StringIO()):
			self.escalate()
		self.assert_PR_untouched(first)

	def test_a_commit_only_origin_has_is_never_overwritten(self):
		self.pushed_PR()
		theirs = self.rig.commit("theirs.txt", "theirs\n", "theirs")
		self.rig.git("push", "-q", "origin", "HEAD")
		self.rig.git("reset", "-q", "--hard", "HEAD~1")
		self.rig.commit("mine.txt", "mine\n", "mine")
		with self.assertRaisesRegex(Die, "could not push factory/7-add-thing"):
			self.escalate()
		self.assert_PR_untouched(theirs)

	def assert_PR_untouched(self, head: str) -> None:
		self.assertEqual(head, self.on_origin())
		self.assertEqual({"factory:building", "builder:sonnet"}, self.gh.labels(8))
		self.assertEqual({"factory:building", "builder:sonnet", "size:M"}, self.gh.labels(7))
		self.assertEqual([], [c for verb in ("POST", "PATCH", "PUT", "DELETE") for c in self.gh.called(verb)])

	def local_main_at(self, commit: str) -> None:
		"""origin/main as this checkout last saw it, which GitHub's need not be."""
		before = self.rig.git("rev-parse", "origin/main").strip()
		self.rig.git("update-ref", "refs/remotes/origin/main", commit)
		self.addCleanup(self.rig.git, "update-ref", "refs/remotes/origin/main", before)

	def test_commits_are_counted_when_the_local_base_is_newer(self):
		self.local_main_at(self.rig.commit())
		self.assertEqual("8", self.escalate())
		self.assertTrue(self.rig.remote_has("factory/7-add-thing"))

	def test_commits_are_counted_when_the_local_base_is_older(self):
		rig = self.rig
		old = rig.git("rev-parse", "main").strip()
		rig.commit("merged.txt", "merged\n", "merged")
		rig.git("push", "-q", "origin", "HEAD:main")
		self.addCleanup(rig.git, "push", "-q", "--force", "origin", f"{old}:refs/heads/main")
		self.local_main_at(old)
		self.assertEqual("", self.escalate())
		self.assertFalse(rig.remote_has("factory/7-add-thing"))
		self.assertIn("factory:ready", self.gh.labels(7))

	def test_a_base_that_cannot_be_fetched_changes_nothing(self):
		self.rig.commit()
		url = self.rig.git("config", "remote.origin.url").strip()
		self.rig.git("config", "remote.origin.url", (self.rig.repo.tmp / "missing.git").as_posix())
		self.addCleanup(self.rig.git, "config", "remote.origin.url", url)
		with self.assertRaisesRegex(Die, "could not fetch origin/main"):
			self.escalate()
		self.assertEqual({"factory:building", "builder:sonnet", "size:M"}, self.gh.labels(7))

	def test_a_branch_that_names_another_item_opens_no_PR(self):
		"""#118: `escalate 7` on factory/3-other would open the PR that closes item 3 on merge"""
		self.rig.fresh_branch("factory/3-other")
		self.rig.commit()
		with self.assertRaises(Die) as caught:
			self.escalate()
		self.assertIn("names item 3, not 7", str(caught.exception))
		self.assertEqual([], self.gh.called("POST", "pulls"))
		self.assertEqual({"factory:building", "builder:sonnet", "size:M"}, self.gh.labels(7))

	def assert_refused(self, *says: str, pr: str = "") -> None:
		with self.assertRaises(Die) as caught:
			self.escalate(pr)
		for part in says:
			self.assertIn(part, str(caught.exception))
		self.assertEqual([], self.gh.called("POST") + self.gh.called("PATCH") + self.gh.called("DELETE") + self.gh.called("PUT"))
		self.assertEqual([], self.rig.runs())

	def test_a_PR_whose_branch_names_another_item_changes_nothing(self):
		"""#193: `escalate 7 "<why>" 8` with PR 8 on item 12's branch moved both items"""
		self.gh.add_issue(number=12, labels=["factory:review", "builder:sonnet"])
		self.gh.add_pr(number=8, labels=["factory:review", "builder:sonnet"], branch="factory/12-work", body="Closes #7")
		self.assert_refused("PR #8", "names item 12, not 7", pr="8")

	def test_a_PR_whose_branch_names_no_item_changes_nothing(self):
		self.gh.add_pr(number=8, labels=["factory:review", "builder:sonnet"], branch="hotfix-thing", body="Closes #7")
		self.assert_refused("PR #8", "names no item, not 7", pr="8")

	def test_a_PR_that_cannot_be_read_changes_nothing(self):
		self.assert_refused("could not read PR #8", pr="8")

	def test_a_checked_out_branch_that_names_no_item_opens_no_PR(self):
		self.rig.fresh_branch("hotfix-thing", pushed=True)
		self.rig.commit()
		self.assert_refused("hotfix-thing names no item, not 7")
		self.assertFalse(self.rig.remote_has("hotfix-thing"))

	def test_an_empty_branch_sends_the_item_back_to_ready_for_opus(self):
		self.assertEqual("", self.escalate())
		self.assertEqual({"factory:ready", "builder:opus", "routed:escalated", "size:M"}, self.gh.labels(7))
		self.assertEqual([], self.gh.called("POST", "pulls"))
		self.assertFalse(self.rig.remote_has("factory/7-add-thing"))

	def test_the_base_branch_is_never_pushed_or_opened(self):
		self.rig.git("checkout", "-q", "main")
		self.assertEqual("", self.escalate())
		self.assertIn("factory:ready", self.gh.labels(7))

	def test_outside_a_checkout_the_item_goes_back_to_ready(self):
		out = io.StringIO()
		with mock.patch.object(worktree, "top", side_effect=Die("not a git checkout")), contextlib.redirect_stdout(out):
			self.assertEqual("", self.escalate(repo=None))
		self.assertEqual("pushed nothing: not run in a checkout\n", out.getvalue())
		self.assertIn("factory:ready", self.gh.labels(7))

	def test_run_without_a_PR_looks_at_the_checkout_it_runs_in(self):
		self.rig.commit()
		out = io.StringIO()
		with mock.patch.object(worktree, "top", return_value=self.rig.root), contextlib.redirect_stdout(out):
			escalate.run(self.rig.ctx, self.rig.tracker, self.rig.forge, ["7", WHY])
		self.assertEqual("ESCALATED issue=7 pr=8\n", out.getvalue())

	def test_a_failed_push_stops_with_a_message(self):
		self.rig.commit()
		self.rig.git("config", "remote.origin.pushurl", (self.rig.repo.tmp / "missing.git").as_posix())
		try:
			with self.assertRaises(Die) as caught:
				self.escalate()
			self.assertIn("could not push factory/7-add-thing", str(caught.exception))
			self.assertEqual([], self.gh.called("POST", "pulls"))
			self.assertEqual({"factory:building", "builder:sonnet", "size:M"}, self.gh.labels(7))
		finally:
			self.rig.git("config", "--unset", "remote.origin.pushurl")

	def test_a_branch_the_scan_refuses_changes_nothing(self):
		self.use_gitleaks(real_gitleaks())
		self.rig.commit("d.txt", f'aws_key = "{REAL_KEY}"\n', "d")
		self.rig.commit("e.txt", "e\n", "e")
		self.assert_stops_and_changes_nothing("GATE=fail:secret")

	def test_a_branch_the_scan_passes_is_escalated_with_real_gitleaks(self):
		self.use_gitleaks(real_gitleaks())
		self.rig.commit()
		self.assertEqual("8", self.escalate())
		self.assertTrue(self.rig.remote_has("factory/7-add-thing"))

	def test_a_scan_that_cannot_run_changes_nothing(self):
		self.use_gitleaks(None)
		self.rig.commit()
		self.assert_stops_and_changes_nothing("GATE=fail:scanner")

	def test_the_scan_keeps_the_log_the_gate_wrote_for_the_commit(self):
		sha = self.rig.commit()
		log = self.rig.ctx.logs / f"gate-{sha[:12]}.log"
		log.write_text("the gate's\n", encoding="utf-8")
		self.escalate()
		self.assertEqual("the gate's\n", log.read_text(encoding="utf-8"))

	def test_the_scan_after_a_gate_on_the_commit_writes_a_log_of_its_own(self):
		sha = self.rig.commit()
		with contextlib.redirect_stdout(io.StringIO()):
			self.assertEqual(0, gate.gate(self.rig.ctx, self.rig.forge, self.rig.root))
		self.escalate()
		own = self.rig.ctx.logs / f"gate-{sha[:12]}-2.log"
		self.assertTrue(own.read_text(encoding="utf-8").startswith("== secret scan (before push)\n"))

	def test_a_tag_on_the_branch_is_not_pushed(self):
		self.rig.commit()
		self.rig.git("config", "push.followTags", "true")
		self.addCleanup(self.rig.git, "config", "--unset", "push.followTags")
		self.rig.git("tag", "-a", "v-test", "-m", "note")
		self.addCleanup(self.rig.git, "tag", "-d", "v-test")
		self.escalate()
		self.assertTrue(self.rig.remote_has("factory/7-add-thing"))
		self.assertEqual("", self.rig.git("ls-remote", "--tags", "origin"))

	def test_a_submodule_s_own_branch_is_not_pushed(self):
		rig = BuilderRig()
		self.addCleanup(rig.close)
		rig.fresh_branch("factory/7-add-thing")
		sub = rig.add_submodule("factory/7-add-thing")
		rig.git("config", "push.recurseSubmodules", "on-demand")
		rig.gh.add_issue(number=7, title="Add the thing", labels=["factory:building", "builder:sonnet"])
		escalate.escalate(rig.ctx, rig.tracker, rig.forge, "7", WHY, repo=rig.root)
		self.assertTrue(rig.remote_has("factory/7-add-thing"))
		self.assertEqual("", rig.git("ls-remote", sub.as_posix(), "refs/heads/factory/*"))

	def test_a_wrong_command_line_is_a_usage_error(self):
		for args in ([], ["7"], ["7", WHY, "8", "9"], ["7", ""]):
			with self.assertRaises(Usage):
				escalate.run(self.rig.ctx, self.rig.tracker, self.rig.forge, args)


if __name__ == "__main__":
	unittest.main()
