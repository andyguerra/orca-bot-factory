"""open-pr (the builder opens the PR once the gate is green on HEAD) over the GitHub fake and a real checkout with an origin.
The old open-pr.sh had no test; these cover what it did."""
from __future__ import annotations

import contextlib
import io
import subprocess
import sys
import unittest
from unittest import mock

from factory.errors import Die, Usage
from factory.ports import Refused
from line import changelog, open_pr, worktree
from linerig import BuilderRig


SUMMARY = "Adds the thing.\n\nNeeds: a cleanup pass on my own diff → deslop\nChecked: the retry was never tried → tried it, it works\n"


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
		self.summary(SUMMARY)

	def open(self, item: str = "7") -> str:
		root = self.rig.root
		return open_pr.open_pr(self.rig.ctx, self.rig.tracker, self.rig.forge, item, root, worktree.branch(root), worktree.head(root))

	def summary(self, text: str) -> None:
		(self.rig.ctx.state_dir / "summary-7.md").write_text(text, encoding="utf-8", newline="\n")

	def test_the_PR_is_opened_for_the_branch_against_the_base(self):
		self.assertEqual("8", self.open())
		pr = self.gh.items[8]
		self.assertEqual(("Add the thing", "factory/7-add-thing", "main"), (pr["title"], pr["head_ref"], pr["base"]))

	def test_the_body_has_the_summary_the_gate_footer_and_names_the_item(self):
		self.open()
		self.assertEqual(f"Closes #7\n\nAdds the thing.\n\nNeeds: a cleanup pass on my own diff → deslop\nChecked: the retry was never tried → tried it, it works\n\n---\nBuilder·sonnet · gate `factory/checks` green on {self.sha[:12]}"
			"\n\n<!-- factory:item=7 -->", self.gh.items[8]["body"])

	def test_a_summary_without_the_needs_line_opens_nothing(self):
		"""#26: the builder says what each need of its steps was done with; a list it only reads gets skipped."""
		for text in (None, "Adds the thing.\n", "Adds the thing.\nNeeds: a cleanup pass\n"):
			with self.subTest(text=text):
				path = self.rig.ctx.state_dir / "summary-7.md"
				path.unlink(missing_ok=True)
				if text is not None:
					self.summary(text)
				with self.assertRaises(Die) as caught:
					self.open()
				self.assertEqual(f"{path} has no `Needs: <need> → <skill or \"by hand\">` line: add one, with one entry per need "
					"your role file's steps name. Nothing written.", str(caught.exception))
				self.assertEqual([], self.gh.called("POST"))
				self.assertEqual({"factory:building", "builder:sonnet", "size:S"}, self.gh.labels(7))

	def test_a_PR_sent_back_to_review_needs_the_line_too(self):
		self.gh.add_pr(number=8, branch="factory/7-add-thing", labels=["factory:rework", "builder:sonnet"], body="Closes #7")
		self.summary("Fixed it.\n")
		with self.assertRaises(Die):
			self.open()
		self.assertEqual({"factory:rework", "builder:sonnet"}, self.gh.labels(8))

	def test_a_summary_without_the_checked_line_opens_nothing(self):
		"""#234: the builder says what the fresh helper found in the diff and what it did about it."""
		needs = "Adds the thing.\n\nNeeds: a cleanup pass → deslop\n"
		for line in ("", "Checked:\n", "Checked: \nnothing found\n", "Checked: a stale label\n", "Checked: a stale label → \n", "Checked: → fixed\n",
				f"{open_pr.CHECKED_FORMAT}\n", "Checked: no helper (<why>), read it myself: <what you found> → <what was done>\n",  # the placeholders (#278)
				"Checked: no helper (<why>), read it myself: nothing found\n",
				"- Checked: a stale label → fixed\n", "**Checked:** a stale label → fixed\n", "Checked: Nothing found\n"):
			with self.subTest(line=line):
				self.summary(needs + line)
				with self.assertRaises(Die) as caught:
					self.open()
				self.assertEqual(f"{self.rig.ctx.state_dir / 'summary-7.md'} has no `Checked: <what the helper found> → <what was done>` line "
					"(or `Checked: nothing found`; when the helper failed, `Checked: no helper (<why>), read it myself: <what you found> → <what was done>`), "
					"filled in, in these letters, with nothing before `Checked: `, no list dash and no bold: PLAYBOOK §Builder step 7a. Nothing written.",
					str(caught.exception))
				self.assertEqual([], self.gh.called("POST"))
				self.assertEqual({"factory:building", "builder:sonnet", "size:S"}, self.gh.labels(7))

	def test_a_builder_whose_helper_failed_can_say_so_and_that_it_found_nothing(self):
		self.summary("Adds the thing.\n\nNeeds: a cleanup pass → deslop\nChecked: no helper (timeout), read it myself: nothing found\n")
		self.assertEqual("8", self.open())

	def test_a_builder_whose_helper_failed_can_say_what_it_found_itself(self):
		self.summary("Adds the thing.\n\nNeeds: a cleanup pass → deslop\nChecked: no helper (timeout), read it myself: a stale label → fixed\n")
		self.assertEqual("8", self.open())

	def test_a_rework_cannot_pass_with_the_checked_line_of_the_round_before(self):
		"""#278: the summary file outlives the run."""
		self.open()
		path = self.rig.ctx.state_dir / "summary-7.md"
		self.assertEqual(SUMMARY.replace("Checked: the retry was never tried → tried it, it works\n", ""), path.read_text(encoding="utf-8"))
		self.gh.items[8]["labels"] = ["factory:rework", "builder:sonnet"]
		with self.assertRaises(Die):
			self.open()

	def test_an_open_pr_that_stops_earlier_keeps_the_checked_line(self):
		self.gh.fail("POST", "/pulls")
		with self.assertRaises(Refused):
			self.open()
		self.assertEqual(SUMMARY, (self.rig.ctx.state_dir / "summary-7.md").read_text(encoding="utf-8"))

	def test_a_rework_without_the_checked_line_changes_nothing(self):
		self.gh.add_pr(number=8, branch="factory/7-add-thing", labels=["factory:rework", "builder:sonnet"], body="Closes #7")
		self.summary("Fixed it.\n\nNeeds: a cleanup pass → deslop\n")
		with self.assertRaises(Die):
			self.open()
		self.assertEqual(("Closes #7", {"factory:rework", "builder:sonnet"}), (self.gh.items[8]["body"], self.gh.labels(8)))

	def test_a_closing_word_before_another_issue_opens_nothing(self):
		"""#113: GitHub would close issue 13 when item 7's PR merges."""
		words = ("close", "closes", "closed", "fix", "fixes", "fixed", "resolve", "resolves", "resolved")
		texts = [f"{w}{colon} #13" for w in words for colon in ("", ":")]
		for text in (*texts, "this FIXES #13.", "a stray `fixes #13`", "Closes #7, #13"):
			with self.subTest(text=text):
				self.summary(f"{text}\n\n{SUMMARY}")
				with self.assertRaises(Die) as caught:
					self.open()
				self.assertEqual(f"{self.rig.ctx.state_dir / 'summary-7.md'} has a closing word before #13, which GitHub would close with "
					"item 7 on merge: use other words, such as \"issue 13\". Nothing written.", str(caught.exception))
				self.assertEqual([], self.gh.called("POST"))
				self.assertEqual({"factory:building", "builder:sonnet", "size:S"}, self.gh.labels(7))

	def test_a_rework_with_a_closing_word_before_another_issue_changes_nothing(self):
		self.gh.add_pr(number=8, branch="factory/7-add-thing", labels=["factory:rework", "builder:sonnet"], body="Closes #7")
		self.summary(f"This fixes #13.\n\n{SUMMARY}")
		with self.assertRaises(Die):
			self.open()
		self.assertEqual(("Closes #7", {"factory:rework", "builder:sonnet"}), (self.gh.items[8]["body"], self.gh.labels(8)))

	def test_a_summary_that_closes_only_its_item_or_mentions_another_issue_opens_the_PR(self):
		self.summary(f"Closes #7, fixes: #7. See #13, after #13; prefixes #13.\n\n{SUMMARY}")
		self.assertEqual("8", self.open())
		self.assertEqual({"factory:review", "builder:sonnet", "size:S"}, self.gh.labels(8))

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

	def body(self, lane: str = "sonnet") -> str:
		return (f"Closes #7\n\nAdds the thing.\n\nNeeds: a cleanup pass on my own diff → deslop\nChecked: the retry was never tried → tried it, it works\n\n---\n"
			f"Builder·{lane} · gate `factory/checks` green on {self.sha[:12]}\n\n<!-- factory:item=7 -->")

	def test_a_rework_rewrites_the_body_from_the_summary_and_names_the_item_again(self):
		"""#40: a body edited by hand lost `Closes #N` and the mark, and the item was orphaned on merge."""
		self.gh.add_pr(number=8, branch="factory/7-add-thing", labels=["factory:rework", "builder:sonnet"],
			body="Round 1 summary, edited by hand")
		self.open()
		self.assertEqual(self.body(), self.gh.items[8]["body"])

	def test_after_an_escalation_the_body_is_the_builders_summary_not_the_escalation_note(self):
		"""#40: escalate opens the PR with its note; the Reviewer read that note as the PR's description."""
		self.rig.forge.open("factory/7-add-thing", "main", "Add the thing",
			"Builder Sonnet did not finish (gate failed twice: x); Opus continues on this branch.", "7", ["builder:opus"])
		self.gh.items[7]["labels"] = ["factory:building", "builder:opus", "size:S"]
		self.open()
		self.assertEqual(self.body("opus"), self.gh.items[8]["body"])

	def test_a_damaged_body_that_names_another_item_is_still_rewritten(self):
		"""#40 review round 2: the description is what open-pr repairs, so it cannot decide whose PR this is."""
		for damaged in ("Round 1 summary, edited by hand. Also fixes #12 along the way.",
				"Closes #7\n\nSame failure as #13, whose body lost `<!-- factory:item=13 -->`.",
				"Closes #7\n\nSame failure as before: `<!-- factory:item=N -->`."):
			with self.subTest(body=damaged):
				self.gh.items.pop(8, None)
				self.summary(SUMMARY)
				self.gh.add_pr(number=8, branch="factory/7-add-thing", labels=["factory:rework", "builder:sonnet"], body=damaged)
				self.open()
				self.assertEqual(self.body(), self.gh.items[8]["body"])

	def test_a_first_open_pr_for_an_item_the_branch_does_not_name_opens_nothing(self):
		"""#89: item 9 on item 7's branch would open a PR that closes 9 when it merges."""
		self.gh.add_issue(number=9, labels=["factory:building", "builder:sonnet"])
		(self.rig.ctx.state_dir / "summary-9.md").write_text(SUMMARY, encoding="utf-8", newline="\n")
		with self.assertRaises(Die) as e:
			self.open("9")
		self.assertIn("factory/7-add-thing is not item 9's branch", str(e.exception))
		self.assertEqual([], [n for n, i in self.gh.items.items() if i.get("pr")])

	def test_the_branch_PR_of_another_item_is_not_rewritten(self):
		"""#40 review: open-pr 9 on item 7's branch would turn PR #8 into `Closes #9`."""
		self.gh.add_pr(number=8, branch="factory/7-add-thing", labels=["factory:rework"], body="x\n\n<!-- factory:item=7 -->")
		self.gh.add_issue(number=9, labels=["factory:building", "builder:sonnet"])
		(self.rig.ctx.state_dir / "summary-9.md").write_text(SUMMARY, encoding="utf-8", newline="\n")
		with self.assertRaises(Die):
			self.open("9")
		self.assertEqual("x\n\n<!-- factory:item=7 -->", self.gh.items[8]["body"])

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

	def test_a_project_without_the_factorys_changelog_folder_needs_no_changelog_file(self):
		"""#59: the check is for the factory's own repo; a project's own engine/ folder is not factory code."""
		sha = self.rig.commit("engine/physics.py", "x = 1\n")
		self.gh.add_status(sha, "success")
		self.assertEqual("8", self.open())


REFUSED = ("the branch changes lines/dev/py/line/thing.py but adds no file under lines/dev/changelog/: add "
	"lines/dev/changelog/<YYYY-MM-DD>-7.md with the one line PLAYBOOK §Builder step 7 gives, or, for a pure test or doc fix, "
	"a line `Changelog: none (<reason>)` in both the PR summary (for open-pr) and the last commit message (for verify.sh)")


class ChangelogTest(unittest.TestCase):
	"""#59: a PR changing the factory's engine/ or lines/ adds a changelog file; #53 left it out and two reviewers caught it."""

	@classmethod
	def setUpClass(cls):
		cls.rig = BuilderRig()
		cls.rig.git("checkout", "-q", "main")
		cls.rig.commit("lines/dev/changelog/2026-01-01-1.md", "- 2026-01-01 · owner · old\n", "changelog")
		cls.rig.git("push", "-q", "origin", "main")

	@classmethod
	def tearDownClass(cls):
		cls.rig.close()

	def setUp(self):
		self.rig.reset()
		self.gh = self.rig.gh
		self.rig.fresh_branch("factory/7-add-thing")
		self.gh.add_issue(number=7, title="Add the thing", labels=["factory:building", "builder:opus", "size:S"])
		self.summary = self.rig.ctx.state_dir / "summary-7.md"
		self.summary.write_text(SUMMARY, encoding="utf-8", newline="\n")

	def build(self, *paths: str, message: str = "work") -> str:
		for p in paths:
			sha = self.rig.commit(p, "changed\n", message)
		self.gh.add_status(sha, "success")
		return sha

	def open(self, sha: str) -> str:
		return open_pr.open_pr(self.rig.ctx, self.rig.tracker, self.rig.forge, "7", self.rig.root, "factory/7-add-thing", sha)

	def test_line_code_without_a_changelog_file_opens_nothing_and_says_what_to_add(self):
		sha = self.build("lines/dev/py/line/thing.py")
		with self.assertRaises(Die) as caught:
			self.open(sha)
		self.assertEqual(REFUSED + ". No PR opened.", str(caught.exception))
		self.assertEqual([], self.gh.called("POST"))
		self.assertEqual({"factory:building", "builder:opus", "size:S"}, self.gh.labels(7))

	def test_a_new_changelog_file_lets_it_open(self):
		self.assertEqual("8", self.open(self.build("lines/dev/py/line/thing.py", "lines/dev/changelog/2026-12-21-7.md")))

	def test_changelog_none_in_the_summary_lets_it_open(self):
		self.summary.write_text(SUMMARY + "Changelog: none (a test helper rename)\n", encoding="utf-8", newline="\n")
		self.assertEqual("8", self.open(self.build("lines/dev/py/line/thing.py")))

	def test_tests_and_edits_to_existing_changelog_files_need_no_new_one(self):
		sha = self.build("lines/dev/tests/test_thing.py", "engine/tests/test_thing.py", "lines/dev/changelog/2026-01-01-1.md")
		self.assertEqual("8", self.open(sha))

	def test_editing_an_existing_changelog_file_does_not_count_as_adding_one(self):
		sha = self.build("lines/dev/py/line/thing.py", "lines/dev/changelog/2026-01-01-1.md")
		with self.assertRaises(Die) as caught:
			self.open(sha)
		self.assertEqual(REFUSED + ". No PR opened.", str(caught.exception))

	def test_changelog_none_without_a_reason_is_refused(self):
		sha = self.build("lines/dev/py/line/thing.py")
		for line in ("Changelog: none", "Changelog: none ()", "Changelog: none (<reason>)"):
			with self.subTest(line=line):
				self.summary.write_text(f"{SUMMARY}{line}\n", encoding="utf-8", newline="\n")
				with self.assertRaises(Die):
					self.open(sha)

	def test_verify_refuses_the_branch_unless_its_last_commit_says_changelog_none(self):
		self.build("engine/py/factory/thing.py")
		self.assertEqual(REFUSED.replace("lines/dev/py/line/thing.py", "engine/py/factory/thing.py").replace("-7.md", "-<issue>.md"),
			changelog.on_branch(self.rig.root, "origin/main"))
		self.rig.git("commit", "-q", "--allow-empty", "-m", "test: rename a helper\n\nChangelog: none (a test helper rename)")
		self.assertEqual("", changelog.on_branch(self.rig.root, "origin/main"))

	def test_in_ci_the_exception_is_read_past_githubs_merge_commit(self):
		"""actions/checkout puts HEAD on a merge of the PR into the base, whose message never has the line."""
		self.build("engine/py/factory/thing.py")
		self.rig.git("checkout", "-q", "--detach", "origin/main")
		self.rig.git("merge", "-q", "--no-ff", "-m", "Merge abc into def", "factory/7-add-thing")
		self.assertTrue(changelog.on_branch(self.rig.root, "origin/main").startswith("the branch changes engine/py/factory/thing.py "))
		self.rig.git("checkout", "-q", "factory/7-add-thing")
		self.rig.git("commit", "-q", "--allow-empty", "-m", "test: rename a helper\n\nChangelog: none (a test helper rename)")
		self.rig.git("checkout", "-q", "--detach", "origin/main")
		self.rig.git("merge", "-q", "--no-ff", "-m", "Merge abc into def", "factory/7-add-thing")
		self.assertEqual("", changelog.on_branch(self.rig.root, "origin/main"))

	def test_verify_passes_on_main_and_fails_without_a_base(self):
		self.rig.git("checkout", "-q", "main")
		self.assertEqual("", changelog.on_branch(self.rig.root, "origin/main"))
		self.assertTrue(changelog.on_branch(self.rig.root, "origin/nowhere").startswith("cannot check the changelog file: "))

	def test_the_script_exits_1_with_the_reason(self):
		self.build("lines/dev/py/line/thing.py")
		r = subprocess.run([sys.executable, "-I", changelog.__file__, "origin/main"], cwd=self.rig.root, capture_output=True,
			text=True, encoding="utf-8")
		self.assertEqual((1, True), (r.returncode, r.stdout.startswith("the branch changes lines/dev/py/line/thing.py but ")))
		self.build("lines/dev/changelog/2026-12-21-7.md")
		r = subprocess.run([sys.executable, "-I", changelog.__file__, "origin/main"], cwd=self.rig.root, capture_output=True)
		self.assertEqual((0, b""), (r.returncode, r.stdout))


if __name__ == "__main__":
	unittest.main()
