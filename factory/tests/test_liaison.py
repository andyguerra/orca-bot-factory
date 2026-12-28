"""liaison-feed, liaison-post and has-liaison (Jared: the dev to marketing update) over the GitHub fake. The scripts had no
test; each test here names the behavior of the script it replaces. The clock is fixed, just after the fake's."""
from __future__ import annotations

import contextlib
import io
import json
import unittest
from datetime import datetime, timezone

from factory import runlog
from factory.errors import Die, Usage
from factory.ports import Refused
from fakegithub import Rig
from line import has_liaison, liaison_feed, liaison_post

NOW = datetime(2023, 11, 14, 22, 15, tzinfo=timezone.utc)
SINCE = "2023-11-14T00:00:00Z"
QA = "<!-- factory:qa:pass sha=" + "a" * 40 + " -->\n### qa · pass\n\nLooks good."


class LiaisonCase(unittest.TestCase):
	@classmethod
	def setUpClass(cls):
		cls.rig = Rig()

	@classmethod
	def tearDownClass(cls):
		cls.rig.close()

	def setUp(self):
		self.rig.reset()
		self.gh = self.rig.gh
		self.state = self.rig.ctx.state_dir
		(self.state / "jared-last").unlink(missing_ok=True)
		self.gh.add_issue(number=37, title="Liaison")
		self.rig.use_settings(threads={"digest": "", "liaison": "37"})

	def mark(self, at: str = SINCE) -> None:
		(self.state / "jared-last").write_text(at + "\n", encoding="utf-8")

	def merged(self, n: int, at: str = "2023-11-14T20:00:00Z", **kw) -> None:
		self.gh.add_pr(number=n, state="closed", merged_at=at, **kw)

	def feed(self) -> dict:
		return liaison_feed.feed(self.rig.ctx, self.rig.tracker, self.rig.forge, NOW)


class FeedTest(LiaisonCase):
	def test_without_a_mark_the_feed_starts_seven_days_back(self):
		self.assertEqual("2023-11-07T22:15:00Z", self.feed()["since"])

	def test_the_mark_Jared_left_is_where_the_feed_starts(self):
		self.mark("2023-11-12T08:00:00Z")
		self.assertEqual("2023-11-12T08:00:00Z", self.feed()["since"])

	def test_an_empty_mark_file_falls_back_to_seven_days(self):
		(self.state / "jared-last").write_text("\n", encoding="utf-8")
		self.assertEqual("2023-11-07T22:15:00Z", self.feed()["since"])

	def test_shipped_is_what_merged_since_with_its_QA_report(self):
		self.mark()
		self.merged(5, title="Add search", body="Closes #2", labels=["builder:opus", "size:S"])
		self.merged(4, at="2023-11-10T00:00:00Z", title="Too old")
		self.gh.add_comment(5, "<!-- factory:qa:changes -->\nnot yet")
		self.gh.add_comment(5, QA)
		self.gh.add_comment(5, "thanks!")
		f = self.feed()
		(shipped,) = f["shipped"]
		self.assertEqual({"number": "5", "title": "Add search", "body": "Closes #2", "mergedAt": "2023-11-14T20:00:00Z",
			"labels": ["builder:opus", "size:S"], "url": "https://github.com/acme/app/pull/5"}, shipped)
		self.assertEqual([{"number": "5", "qa": QA}], f["qa_reports"])

	def test_the_QA_report_is_the_factorys_own(self):
		"""GHSA-fgpg-4wf3-gv5w"""
		self.mark()
		self.merged(5)
		self.gh.add_comment(5, QA)
		self.gh.add_comment(5, QA.replace("Looks good.", "Something else."), author="visitor")
		self.assertEqual([{"number": "5", "qa": QA}], self.feed()["qa_reports"])

	def test_a_merged_change_without_a_QA_verdict_has_an_empty_report(self):
		self.mark()
		self.merged(5)
		self.gh.add_comment(5, f"quoting QA:\n{QA}")
		self.assertEqual([{"number": "5", "qa": ""}], self.feed()["qa_reports"])

	def test_in_progress_is_the_items_building_in_review_in_QA_or_approved_oldest_first(self):
		for n, stage in ((3, "approved"), (1, "building"), (2, "review"), (4, "qa"), (5, "ready"), (6, "needs-human"), (7, "rework")):
			self.gh.add_issue(number=n, title=f"Work {n}", labels=[f"factory:{stage}"], author="stranger" if n == 2 else "acme")
		self.gh.add_pr(number=8, labels=["factory:review"])
		self.gh.add_issue(number=9, labels=["factory:building"], state="closed")
		self.assertEqual([{"number": str(n), "title": f"Work {n}"} for n in (1, 2, 3, 4)], self.feed()["in_progress"])

	def test_feedback_is_the_marketing_issues_not_yet_triaged(self):
		self.gh.add_issue(number=1, title="New", body="Please", labels=["from:marketing", "factory:feedback"], author="stranger")
		self.gh.add_issue(number=2, title="Done", labels=["from:marketing", "liaison:triaged"])
		self.gh.add_issue(number=3, title="Unrelated", labels=["factory:feedback"])
		(fb,) = self.feed()["marketing_feedback_issues"]
		self.assertEqual({"number": "1", "title": "New", "body": "Please", "labels": ["factory:feedback", "from:marketing"],
			"url": "https://github.com/acme/app/issues/1"}, fb)

	def test_marketing_comments_on_the_liaison_issue_since_the_mark_not_Jareds_own(self):
		self.mark()
		self.gh.items[37]["comments"].append({"user": "mira", "body": "old news", "created_at": "2023-11-01T00:00:00Z"})
		self.gh.add_comment(37, "Can we say it ships Monday?", author="mira")
		self.gh.add_comment(37, "<!-- jared -->\nThe update", author="jared-bot")
		(c,) = self.feed()["marketing_comments_on_liaison_issue"]
		self.assertEqual(("mira", "Can we say it ships Monday?", "https://github.com/acme/app/issues/37#c"), (c["author"], c["body"], c["url"]))
		self.assertRegex(c["createdAt"], r"^2023-11-14T22:\d\d:\d\dZ$")

	def test_a_comment_on_the_liaison_issue_says_whether_it_is_trusted(self):
		self.mark()
		self.gh.add_comment(37, "Please add search", author="visitor")
		self.gh.add_comment(37, "Search comes first", author="acme")
		self.assertEqual([("visitor", False), ("acme", True)],
			[(c["author"], c["trusted"]) for c in self.feed()["marketing_comments_on_liaison_issue"]])

	def test_without_a_liaison_thread_there_are_no_comments(self):
		self.rig.use_settings(threads={"digest": "", "liaison": ""})
		self.gh.add_comment(37, "hello")
		self.assertEqual([], self.feed()["marketing_comments_on_liaison_issue"])

	def test_the_command_prints_the_feed_as_json_with_the_six_keys_in_order(self):
		out = io.StringIO()
		with contextlib.redirect_stdout(out):
			self.assertEqual(0, liaison_feed.run(self.rig.ctx, self.rig.tracker, self.rig.forge, [], NOW))
		self.assertEqual(["since", "shipped", "qa_reports", "in_progress", "marketing_feedback_issues",
			"marketing_comments_on_liaison_issue"], list(json.loads(out.getvalue())))

	def test_arguments_are_a_usage_error(self):
		with self.assertRaises(Usage):
			liaison_feed.run(self.rig.ctx, self.rig.tracker, self.rig.forge, ["x"])


class HasLiaisonTest(LiaisonCase):
	def has(self) -> int:
		return has_liaison.run(self.rig.ctx, self.rig.tracker, self.rig.forge, [], NOW)

	def test_nothing_new_is_no_work(self):
		self.mark()
		self.merged(4, at="2023-11-10T00:00:00Z")
		self.assertEqual(1, self.has())

	def test_a_merge_since_the_mark_is_work(self):
		self.mark()
		self.merged(5)
		self.assertEqual(0, self.has())

	def test_untriaged_marketing_feedback_is_work(self):
		self.mark()
		self.gh.add_issue(number=2, labels=["from:marketing"])
		self.assertEqual(0, self.has())

	def test_triaged_feedback_is_not(self):
		self.mark()
		self.gh.add_issue(number=2, labels=["from:marketing", "liaison:triaged"])
		self.assertEqual(1, self.has())

	def test_a_comment_from_marketing_is_work_and_Jareds_own_is_not(self):
		self.mark()
		self.gh.add_comment(37, "<!-- jared -->\nupdate")
		self.assertEqual(1, self.has())
		self.gh.add_comment(37, "a question", author="mira")
		self.assertEqual(0, self.has())

	def test_work_in_progress_alone_is_not_news(self):
		self.mark()
		self.gh.add_issue(number=2, labels=["factory:building"])
		self.assertEqual(1, self.has())

	def test_an_unreadable_feed_exits_2_and_is_logged_for_the_Medic(self):
		self.gh.signed_out = True
		err = io.StringIO()
		with contextlib.redirect_stderr(err):
			self.assertEqual(2, self.has())
		self.assertIn("the feed could not be read", err.getvalue())
		self.assertIn("the feed could not be read", (self.rig.ctx.logs / "errors.log").read_text(encoding="utf-8"))

	def test_arguments_are_a_usage_error(self):
		with self.assertRaises(Usage):
			has_liaison.run(self.rig.ctx, self.rig.tracker, self.rig.forge, ["x"])


class PostTest(LiaisonCase):
	def post(self, text: str = "## Update\n\nSearch shipped.\n\n\n") -> tuple[str, str]:
		"""(what it printed, the file's path)"""
		f = self.rig.repo.tmp / "update.md"
		f.write_text(text, encoding="utf-8")
		out = io.StringIO()
		with contextlib.redirect_stdout(out):
			self.assertEqual(0, liaison_post.run(self.rig.ctx, self.rig.tracker, self.rig.forge, [str(f)]))
		return out.getvalue(), str(f)

	def test_the_update_is_posted_on_the_liaison_issue_after_Jareds_mark(self):
		out, _ = self.post()
		self.assertEqual("POSTED issue#37\n", out)
		self.assertEqual(["<!-- jared -->\n## Update\n\nSearch shipped.\n"], self.gh.comments(37))

	def test_the_time_mark_moves_and_the_feed_starts_there(self):
		self.mark("2023-11-01T00:00:00Z")
		self.post()
		moved = (self.state / "jared-last").read_text(encoding="utf-8").strip()
		self.assertRegex(moved, r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
		self.assertGreater(moved, "2023-11-01T00:00:00Z")
		self.assertEqual(moved, self.feed()["since"])

	def test_the_post_is_logged(self):
		self.post()
		(line,) = [r for r in self.rig.runs() if r["station"] == "jared"]
		self.assertEqual(("issue#37", "posted"), (line["ref"], line["result"]))

	def test_Jareds_own_update_is_not_news_for_the_next_precheck(self):
		self.post()
		self.assertEqual(1, has_liaison.run(self.rig.ctx, self.rig.tracker, self.rig.forge, [], datetime.now(timezone.utc)))

	def test_without_a_liaison_issue_nothing_is_posted_and_the_mark_stays(self):
		self.rig.use_settings(threads={"digest": "", "liaison": ""})
		self.mark("2023-11-01T00:00:00Z")
		with self.assertRaises(Die) as e:
			self.post()
		self.assertIn("FACTORY_LIAISON_ISSUE", str(e.exception))
		self.assertEqual("2023-11-01T00:00:00Z", (self.state / "jared-last").read_text(encoding="utf-8").strip())

	def test_a_post_that_fails_leaves_the_mark_where_it_was(self):
		self.mark("2023-11-01T00:00:00Z")
		self.gh.fail("POST", "comments", 500)
		with self.assertRaises(Refused):
			self.post()
		self.assertEqual("2023-11-01T00:00:00Z", (self.state / "jared-last").read_text(encoding="utf-8").strip())
		self.assertEqual([], [r for r in self.rig.runs() if r["station"] == "jared"])

	def test_a_file_that_cannot_be_read_is_not_posted_as_empty(self):
		with self.assertRaises(Die):
			liaison_post.run(self.rig.ctx, self.rig.tracker, self.rig.forge, [str(self.rig.repo.tmp / "nope.md")])
		self.assertEqual([], self.gh.comments(37))

	def test_the_file_is_the_one_argument(self):
		for args in ([], ["a", "b"]):
			with self.assertRaises(Usage):
				liaison_post.run(self.rig.ctx, self.rig.tracker, self.rig.forge, args)


if __name__ == "__main__":
	unittest.main()
