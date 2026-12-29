"""digest (the daily digest on the digest thread) over the GitHub fake. Ported from the digest half of the old
digest-test.sh (the setup-github.sh half is still there); each test names its check. The thread rules (the saved issue
while it is open, else the oldest open one labeled factory:digest) are the adapter's, tested in test_github.py."""
from __future__ import annotations

import contextlib
import io
import unittest
from datetime import datetime, timedelta, timezone

from factory import host, runlog
from factory.errors import Die, Usage
from factory.ports import Unverified
from fakegithub import Rig
from line import digest, mouse
from linerig import as_run

NOW = datetime(2023, 11, 14, 22, 15, tzinfo=timezone.utc)  # just after the fake's clock, which starts at 1_700_000_000


class DigestCase(unittest.TestCase):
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

	def digest_thread(self, number: int = 151, saved: str = "") -> None:
		self.gh.add_issue(number=number, labels=["factory:digest"], title="Digest")
		self.rig.use_settings(threads={"digest": saved, "liaison": ""})

	def run_digest(self, *args: str) -> tuple[int, str]:
		out = io.StringIO()
		with contextlib.redirect_stdout(out):
			rc = digest.run(self.rig.ctx, self.rig.tracker, self.rig.forge, list(args), NOW)
		return rc, out.getvalue()

	def today(self) -> str:
		return NOW.astimezone().strftime("%Y-%m-%d")


class ApproveSweepTest(DigestCase):
	"""#125: after posting, the digest takes down the Approve items whose proposal was decided."""

	def decided(self) -> str | None:
		(decided,) = self.rig.sweeps
		return decided

	def setUp(self):
		super().setUp()
		self.digest_thread()
		self.gh.add_issue(number=20, labels=["factory:ready"])
		self.gh.add_issue(number=21, labels=["factory:idea"])
		self.gh.add_issue(number=22, labels=["factory:idea"], state="closed")
		self.link = lambda n: f"https://github.com/{self.rig.settings.repo}/issues/{n}"
		self.run_digest()

	def test_an_issue_that_moved_on_or_closed_is_decided_and_one_at_idea_is_not(self):
		decided = self.decided()
		self.assertEqual("Decided: the issue moved to ready.", decided(self.link(20)))
		self.assertEqual("Decided: the issue was closed.", decided(self.link(22)))
		self.assertIsNone(decided(self.link(21)))

	def test_an_issue_that_cannot_be_read_is_not_decided_and_the_reason_is_logged(self):
		err = io.StringIO()
		with contextlib.redirect_stderr(err):
			self.assertIsNone(self.decided()(self.link(99)))
		self.assertIn("Approve item", err.getvalue())
		self.assertIn("stays", err.getvalue())

	def test_another_projects_issue_is_not_decided_by_this_projects_issue_of_the_same_number(self):
		for n in (20, 22):
			link = f"https://github.com/other/repo/issues/{n}"
			err = io.StringIO()
			with self.subTest(link=link), contextlib.redirect_stderr(err):
				self.assertIsNone(self.decided()(link))
			self.assertIn(f"Approve item for {link} stays: not an issue of this project", err.getvalue())

	def test_the_digest_is_posted_before_the_sweep(self):
		self.assertEqual(1, len(self.gh.comments(151)))


class PostingTest(DigestCase):
	def test_K1_exits_0(self):
		"""K1 exits 0"""
		self.digest_thread()
		self.assertEqual(0, self.run_digest()[0])

	def test_K1_posts_one_comment_to_the_digest_issue(self):
		"""K1 posts 1 comment to #151"""
		self.digest_thread()
		self.gh.add_issue(number=152, labels=["factory:digest"])
		self.run_digest()
		self.assertEqual(1, len(self.gh.comments(151)))
		self.assertEqual([], self.gh.comments(152))

	def test_K2_no_digest_issue_stops_and_points_to_setup(self):
		"""K2 exits 1 | K2 points to setup"""
		with self.assertRaises(Die) as e:  # cli.main prints it and exits 1
			self.run_digest()
		self.assertIn("setup-github.sh", str(e.exception))

	def test_K2_posts_nothing(self):
		"""K2 posts nothing"""
		self.gh.add_issue(number=5, title="Other")
		with self.assertRaises(Die):
			self.run_digest()
		self.assertEqual([], self.gh.called("POST", "comments"))

	def test_a_saved_issue_that_is_closed_is_dropped_for_the_open_labeled_one(self):
		"""closed issue: digest exits 0 | closed issue: digest posts to #151"""
		self.gh.add_issue(number=90, state="closed", labels=["factory:digest"])
		self.digest_thread(151, saved="90")
		self.assertEqual(0, self.run_digest()[0])
		self.assertEqual(1, len(self.gh.comments(151)))
		self.assertEqual([], self.gh.comments(90))

	def test_a_saved_issue_that_is_open_is_used(self):
		self.gh.add_issue(number=90, labels=["factory:digest"])
		self.digest_thread(151, saved="90")
		self.run_digest()
		self.assertEqual(1, len(self.gh.comments(90)))

	def test_signed_out_digest_fails_and_posts_nothing(self):
		"""gh fails: digest exits non-zero | gh fails: digest posts nothing"""
		self.digest_thread()
		self.gh.signed_out = True
		with self.assertRaises(Unverified):  # cli.main logs it and exits 1
			self.run_digest()
		self.gh.signed_out = False
		self.assertEqual([], self.gh.comments(151))

	def test_a_section_that_cannot_be_read_stops_the_digest(self):
		"""a digest that is missing a section is not posted (the old script printed it empty and posted it)"""
		self.digest_thread()
		self.gh.fail("GET", "pulls", 500)
		with self.assertRaises(Unverified):
			self.run_digest()
		self.assertEqual([], self.gh.comments(151))

	def test_a_held_mouse_is_one_line_under_Waiting_on_the_owner(self):
		self.digest_thread()
		self.gh.add_pr(number=7, labels=["factory:qa", "qa:mouse-ok"])
		mouse.claim(as_run(self.rig.ctx, "bot-qa-20260101T090000"), self.rig.forge, "7")
		waiting = self.run_digest()[1].split("**Waiting on the owner**\n")[1].split("\n\n")[0]
		self.assertRegex(waiting, r"^- 🖱 PR #7: bot-qa-20260101T090000 has held the real mouse since 20\S+Z\. If that run has "
			r"stopped, free the mouse from the main checkout: `factory/bin/factory mouse release pr#7`$")

	def test_a_digest_of_an_empty_factory_has_empty_sections(self):
		self.digest_thread()
		_, text = self.run_digest()
		self.assertEqual(f"## 📋 Digest {self.today()}\n\n**Shipped**\n\n**Waiting on the owner**\n\n**In the pipeline**\n"
			"- ready: 0\n- building: 0\n- review: 0\n- qa: 0\n- approved: 0\n\n**Runs in the last 24 hours**\n", text)

	def test_arguments_are_a_usage_error(self):
		with self.assertRaises(Usage):
			self.run_digest("now")


IDEA = "- 💡 #15 Check the lease first (idea to approve)\n"  # ContentTest's one open proposal


class ContentTest(DigestCase):
	def setUp(self):
		super().setUp()
		self.digest_thread()
		gh = self.gh
		gh.add_pr(number=5, title="Add search", labels=["builder:opus", "size:S"], state="closed", merged_at="2023-11-14T20:00:00Z")
		gh.add_pr(number=4, title="Fix the logo", labels=["builder:sonnet"], state="closed", merged_at="2023-11-14T21:00:00Z")
		gh.add_pr(number=3, title="Not a bot change", labels=[], state="closed", merged_at="2023-11-14T21:00:00Z")
		gh.add_pr(number=2, title="Too old", labels=["builder:opus"], state="closed", merged_at="2023-11-10T00:00:00Z")
		gh.add_issue(number=9, title="Pick a plan", labels=["factory:needs-human"], author="stranger")
		gh.add_pr(number=6, title="Stuck change", labels=["factory:needs-human"])
		gh.add_issue(number=10, title="Logo", labels=["factory:design"])
		gh.add_issue(number=11, title="Storage", labels=["factory:arch"])
		gh.add_issue(number=12, title="Next", labels=["factory:ready"])
		gh.add_issue(number=13, title="Another", labels=["factory:ready", "builder:opus"])
		gh.add_issue(number=14, title="Closed", labels=["factory:ready"], state="closed")
		gh.add_issue(number=15, title="Check the lease first", labels=["factory:idea"], author="factory-bot")
		gh.add_issue(number=16, title="Old idea", labels=["factory:idea"], state="closed")
		for station, result, ago in (("shipper", "merged", 1), ("shipper", "merged", 2), ("qa", "pass", 3), ("qa", "pass", 49)):
			runlog.append(self.rig.ctx, station, "pr#1", result, now=NOW - timedelta(hours=ago))

	def test_the_digest_says_what_shipped_what_waits_the_pipeline_and_the_runs(self):
		rc, text = self.run_digest()
		self.assertEqual(f"""## 📋 Digest {self.today()}

**Shipped**
- #4 Fix the logo
- #5 Add search

**Waiting on the owner**
- #9 Pick a plan
- PR #6 Stuck change
- 🎨 #10 Logo (design to be chosen)
- 🏛 #11 Storage (architecture to be closed)

**Waiting on the Navigator**
- 💡 #15 Check the lease first (idea to approve)

**In the pipeline**
- ready: 2
- building: 0
- review: 0
- qa: 0
- approved: 0

**Runs in the last 24 hours**
- 1 qa pass
- 2 shipper merged
""", text)

	def test_a_parked_idea_waits_for_no_one(self):
		"""#278"""
		before = self.run_digest()[1]
		self.gh.add_issue(number=17, title="Some day", labels=["factory:idea", "parked"])
		self.assertEqual(before, self.run_digest()[1])

	def sections(self) -> tuple[str, str]:
		"""(what waits on the owner, what waits on the Navigator) in a digest built now."""
		text = self.run_digest()[1]
		owner = text.split("**Waiting on the owner**\n")[1].split("**In the pipeline**")[0]
		owner, _, navigator = owner.partition("**Waiting on the Navigator**\n")
		return owner, navigator

	def test_a_PR_the_Navigator_was_told_about_waits_on_the_Navigator_with_its_issue(self):
		"""#236"""
		self.gh.add_issue(number=30, title="Unclear work", labels=["factory:needs-human"])
		self.gh.add_pr(number=31, title="Came back twice", labels=["factory:needs-human"], branch="factory/30-work")
		runlog.append(self.rig.ctx, "review", "pr#31", "stuck:navigator")
		runlog.append(self.rig.ctx, "qa", "pr#31", "stale")  # another run's late verdict, refused: nothing moved
		owner, navigator = self.sections()
		self.assertEqual(f"- #30 Unclear work\n- PR #31 Came back twice\n{IDEA}\n", navigator)
		self.assertNotIn("Unclear work", owner)
		self.assertNotIn("Came back twice", owner)
		self.assertIn("- PR #6 Stuck change", owner)

	def test_it_waits_on_the_owner_when_the_message_failed_or_the_Navigator_asked_the_owner(self):
		self.gh.add_issue(number=30, title="Unclear work", labels=["factory:needs-human"])
		self.gh.add_pr(number=31, title="Came back twice", labels=["factory:needs-human"], branch="factory/30-work")
		for after in ([("review", "pr#31", "stuck")], [("review", "pr#31", "stuck:navigator"), ("stage", "pr#31", "needs-human")],
				[("review", "pr#31", "stuck:navigator"), ("stage", "issue#30", "needs-human")]):
			with self.subTest(after=after):
				self.rig.ctx.runs.write_text("", encoding="utf-8")
				for line in after:
					runlog.append(self.rig.ctx, *line)
				owner, navigator = self.sections()
				self.assertEqual(f"{IDEA}\n", navigator)
				self.assertIn("- #30 Unclear work", owner)
				self.assertIn("- PR #31 Came back twice", owner)

	def test_it_is_posted_printed_and_kept_in_the_state_folder(self):
		_, text = self.run_digest()
		self.assertEqual([text], self.gh.comments(151))
		self.assertEqual(text, (self.rig.ctx.state_dir / "digest" / f"{self.today()}.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
	unittest.main()
