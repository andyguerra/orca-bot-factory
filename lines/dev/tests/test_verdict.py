"""verdict (a station's verdict on a PR: the comment with the approved SHA, the stage moves, the round limit, the
message to the Navigator, the mouse release) over the GitHub fake. Ported from the checks of the old ship-test.sh that read verdict.sh's
mark back (K1) and from test_still_mine.py's stage guard (K3); the rest is new."""
from __future__ import annotations

import contextlib
import dataclasses
import io
import unittest
from unittest import mock

from factory import host, lease, notify
from factory.errors import Die, Usage
from factory.ports import ChangeId, Unverified, verdicts_in
from factorytest import config
from fakegithub import Rig
from line import mouse, verdict
from linerig import as_run, in_chat


HEAD = object()  # give()'s default: the commit the run checked is the PR's HEAD at the verdict


def mark(station: str, result: str, sha: str = "a" * 40) -> str:
	return f"<!-- factory:{station}:{result} sha={sha} -->\n### {station} · {result}\n\nreport"


class VerdictCase(unittest.TestCase):
	@classmethod
	def setUpClass(cls):
		cls.rig = Rig()

	@classmethod
	def tearDownClass(cls):
		cls.rig.close()

	def setUp(self):
		host.remove_tree(mouse.lock_dir(self.rig.ctx))
		self.rig.reset()
		self.gh = self.rig.gh
		self.ctx = as_run(self.rig.ctx)
		self.report = self.rig.repo.tmp / "report.md"
		self.report.write_text("What I found.\n\n- one\n- two\n\nNeeds: a correctness review → by hand\n\n", encoding="utf-8", newline="\n")

	def pr(self, *labels: str, body: str = "Closes #12", n: int = 7, branch: str = "factory/12-work") -> str:
		"""PR 7 on the branch of issue 12, at the given labels; returns its HEAD."""
		self.gh.add_issue(number=12, labels=["factory:building", "builder:sonnet"])
		self.gh.add_pr(number=n, labels=list(labels), body=body, branch=branch)
		return self.gh.items[n]["head_sha"]

	def give(self, station: str, result: str, report: bool = True, pr: str = "7", sha: object = HEAD):
		"""(exit code, stdout) of `factory verdict`; a Die is exit 1, its message in `self.why`. Review and QA pass the
		commit the run checked: by default the PR's HEAD as it is now; None passes none."""
		out = io.StringIO()
		if sha is HEAD:
			sha = self.gh.items[int(pr)]["head_sha"] if station in ("review", "qa") and int(pr) in self.gh.items else None
		args = [pr, station, result, str(self.report) if report else ""] + ([sha] if sha is not None else [])
		args = args[:3] if args[3:] == [""] else args
		self.why = ""
		try:
			with contextlib.redirect_stdout(out):
				rc = verdict.run(self.ctx, self.rig.tracker, self.rig.forge, args)
		except Die as e:
			rc, self.why = 1, str(e)
		return rc, out.getvalue()

	def labels(self, n: int) -> str:
		return ",".join(sorted(self.gh.labels(n)))

	def results(self, result: str) -> list[dict]:
		return [r for r in self.rig.runs() if r["result"] == result]

	def earlier_changes(self, count: int) -> None:
		for _ in range(count):
			self.gh.add_comment(7, mark("review", "changes", self.gh.new_sha()))


class StageGuardTest(VerdictCase):
	"""A run that woke up after the other lane finished the PR must not change the stage."""

	def setUp(self):
		super().setUp()
		self.pr("factory:qa", "builder:sonnet")
		self.rc, _ = self.give("review", "pass")

	def test_K3_verdict_refuses(self):
		"""K3 verdict refuses"""
		self.assertEqual(1, self.rc)

	def test_K3_message(self):
		"""K3 message"""
		self.assertEqual("PR #7 is at 'qa', no longer review: another run already finished it. No verdict written; stopping this run.", self.why)

	def test_K3_stale_log(self):
		"""K3 stale log"""
		(stale,) = self.results("stale")
		self.assertEqual("PR is at 'qa', no longer review", stale["note"])
		self.assertEqual(("review", "pr#7"), (stale["station"], stale["ref"]))

	def test_nothing_is_written(self):
		self.assertEqual([], self.gh.comments(7))
		self.assertEqual("builder:sonnet,factory:qa", self.labels(7))
		self.assertEqual("builder:sonnet,factory:building", self.labels(12))

	def test_a_PR_with_no_stage_is_stale_too(self):
		self.gh.items[7]["labels"] = []
		self.assertEqual(1, self.give("qa", "pass")[0])
		self.assertIn("is at 'no stage', no longer qa", self.why)

	def test_every_checked_station_has_its_stage(self):
		for station in ("review", "qa", "design"):
			self.gh.items[7]["labels"] = ["factory:rework"]
			self.assertEqual(1, self.give(station, "pass")[0], station)


class MarkTest(VerdictCase):
	"""The mark the Shipper reads back: the verdict, and the commit it approved."""

	def setUp(self):
		super().setUp()
		self.head = self.pr("factory:qa", "builder:sonnet")

	def test_K1_verdict_writes_the_verdict(self):
		"""K1 verdict.sh writes the verdict"""
		self.assertEqual(0, self.give("qa", "pass")[0])
		self.assertEqual(1, len(self.gh.comments(7)))

	def test_K1_mark_opens_the_comment_with_sha_HEAD(self):
		"""K1 mark opens the comment with sha=<HEAD>"""
		self.give("qa", "pass")
		self.assertEqual(f"<!-- factory:qa:pass sha={self.head} -->", self.gh.comments(7)[0].splitlines()[0])

	def test_K1_the_shipper_can_read_the_mark_back(self):
		"""K1 ship.sh accepts verdict.sh's mark (the Python reader of the mark finds the verdict and its commit)"""
		self.give("qa", "pass")
		(got,) = verdicts_in(self.rig.forge.comments("7"))
		self.assertEqual(("qa", "pass", self.head), (got.station, got.result, got.sha))

	def test_K1_HEAD_read_fails_verdict_exits_with_an_error(self):
		"""K1 HEAD read fails: verdict.sh exits with an error"""
		self.gh.fail("GET", "pulls/7")
		self.assertEqual(1, self.give("qa", "pass")[0])
		self.assertIn("No verdict written", self.why)

	def test_K1_HEAD_read_fails_no_comment_written(self):
		"""...no comment written"""
		self.gh.fail("GET", "pulls/7")
		self.give("qa", "pass")
		self.assertEqual([], self.gh.comments(7))

	def test_K1_HEAD_read_fails_stage_unchanged(self):
		"""...stage unchanged"""
		self.gh.fail("GET", "pulls/7")
		self.give("qa", "pass")
		self.assertEqual("builder:sonnet,factory:qa", self.labels(7))
		self.assertEqual([], self.gh.called("POST"))

	def test_a_HEAD_that_is_not_a_full_sha_writes_nothing(self):
		self.gh.items[7]["head_sha"] = "abc123"
		self.assertEqual(1, self.give("qa", "pass", sha="a" * 40)[0])
		self.assertEqual("could not read the HEAD of PR #7 ('abc123'): no verdict written, run again later.", self.why)
		self.assertEqual([], self.gh.comments(7))

	def test_the_comment_is_mark_heading_then_the_report_without_its_trailing_newlines(self):
		self.give("qa", "pass")
		self.assertEqual(f"<!-- factory:qa:pass sha={self.head} -->\n### qa · pass\n\nWhat I found.\n\n- one\n- two\n\nNeeds: a correctness review → by hand", self.gh.comments(7)[0])

	def test_no_report_file_says_so(self):
		self.gh.items[7]["labels"] = ["factory:design"]
		self.give("design", "pass", report=False)
		self.assertTrue(self.gh.comments(7)[0].endswith("### design · pass\n\n(no report)"))

	def test_a_report_file_that_is_missing_says_so_too(self):
		self.gh.items[7]["labels"] = ["factory:design"]
		self.report.unlink()
		self.give("design", "pass")
		self.assertTrue(self.gh.comments(7)[0].endswith("\n\n(no report)"))

	def test_a_verdict_that_does_not_exist_writes_nothing(self):
		"""A fix: verdict.sh posted the comment first and checked the word after, leaving a mark nobody can read."""
		self.assertEqual(1, self.give("qa", "approve")[0])
		self.assertEqual("invalid verdict: approve", self.why)
		self.assertEqual([], self.gh.comments(7))
		self.assertEqual([], self.gh.called("POST"))

	def test_a_station_that_cannot_be_a_mark_writes_nothing(self):
		self.assertEqual(1, self.give("QA 2", "pass")[0])
		self.assertEqual([], self.gh.comments(7))

	def test_the_printed_line_and_the_run_log(self):
		self.assertEqual((0, "PR=7 STATION=qa VERDICT=pass ROUNDS=0\n"), self.give("qa", "pass"))
		(line,) = self.results("pass")
		self.assertEqual(("qa", "pr#7", 0, "ship"), (line["station"], line["ref"], line["rounds"], line["place"]))


class NeedsLineTest(VerdictCase):
	"""A review or QA report says what each need of the role file's steps was done with, or no verdict is written (#26)."""

	def without_needs(self, text: str = "What I found.\n") -> None:
		self.report.write_text(text, encoding="utf-8", newline="\n")

	def test_a_review_or_QA_report_without_the_line_writes_nothing(self):
		for station in ("review", "qa"):
			for result in ("pass", "changes"):
				with self.subTest(station=station, result=result):
					self.rig.reset()
					self.pr(f"factory:{station}")
					self.without_needs()
					self.assertEqual(1, self.give(station, result)[0])
					self.assertEqual("the report has no `Needs: <need> → <skill or \"by hand\">` line: add one, with one entry per "
						"need your role file's steps name. Nothing written.", self.why)
					self.assertEqual([], self.gh.called("POST"))
					self.assertEqual(f"factory:{station}", self.labels(7))

	def test_no_report_file_or_a_missing_one_has_no_line_either(self):
		self.pr("factory:review")
		self.assertEqual(1, self.give("review", "pass", report=False)[0])
		self.report.unlink()
		self.assertEqual(1, self.give("review", "pass")[0])
		self.assertEqual([], self.gh.comments(7))

	def test_the_word_alone_or_a_line_inside_a_sentence_is_not_the_line(self):
		self.pr("factory:qa")
		for text in ("Needs:\n", "Needs: a review\n", "The Needs: a → b line is missing.\n"):
			with self.subTest(text):
				self.without_needs(text)
				self.assertEqual(1, self.give("qa", "pass")[0])

	def test_a_report_with_the_line_is_accepted_and_kept_whole(self):
		self.pr("factory:review")
		self.without_needs("Fine.\n\nNeeds: a correctness review → code-review · what else it could break → by hand\n")
		self.assertEqual(0, self.give("review", "pass")[0], self.why)
		self.assertTrue(self.gh.comments(7)[0].endswith("Needs: a correctness review → code-review · what else it could break → by hand"))

	def test_a_design_verdict_needs_no_line(self):
		self.pr("factory:design")
		self.without_needs()
		self.assertEqual(0, self.give("design", "pass")[0], self.why)


class StageMovesTest(VerdictCase):
	def moved(self, labels: tuple[str, ...], station: str, result: str, pr_stage: str, item_stage: str) -> None:
		self.pr(*labels)
		self.assertEqual(0, self.give(station, result)[0], self.why)
		self.assertEqual((pr_stage, item_stage), tuple(next(x for x in self.gh.items[n]["labels"] if x.startswith("factory:")) for n in (7, 12)))

	def test_a_review_pass_moves_the_PR_and_the_item_to_qa(self):
		self.moved(("factory:review",), "review", "pass", "factory:qa", "factory:qa")

	def test_a_QA_pass_approves_both(self):
		self.moved(("factory:qa",), "qa", "pass", "factory:approved", "factory:approved")

	def test_a_design_pass_approves_both(self):
		self.moved(("factory:design",), "design", "pass", "factory:approved", "factory:approved")

	def test_changes_send_the_PR_to_rework_and_the_item_back_to_building(self):
		self.moved(("factory:review",), "review", "changes", "factory:rework", "factory:building")

	def test_the_branch_names_the_item_not_the_body_mark(self):
		"""#118: a PR on factory/12-work whose mark names item 13 moves item 12 and leaves 13 alone"""
		self.gh.add_issue(number=13, labels=["factory:ready"])
		self.pr("factory:review", body="Closes #13\n\n<!-- factory:item=13 -->")
		self.assertEqual(0, self.give("review", "changes")[0], self.why)
		self.assertEqual(("factory:rework", "factory:building", "factory:ready"),
			tuple(next(x for x in self.gh.items[n]["labels"] if x.startswith("factory:")) for n in (7, 12, 13)))

	def test_the_needs_you_flag_is_keyed_on_the_branchs_item(self):
		self.gh.add_issue(number=13, labels=["factory:ready"])
		self.pr("factory:review", body="Closes #13\n\n<!-- factory:item=13 -->")
		self.give("review", "needs-human")
		self.assertEqual([f"https://github.com/{self.rig.settings.repo}/issues/12"], [link for link, _ in self.rig.flags])
		self.assertEqual([("12", "review gave needs-human on PR #7")], self.rig.alerts)

	def test_a_branch_that_names_no_item_moves_no_item(self):
		self.pr("factory:review", branch="hotfix-thing", body="Closes #12\n\n<!-- factory:item=12 -->")
		self.assertEqual(0, self.give("review", "needs-human")[0], self.why)
		self.assertEqual("factory:needs-human", next(x for x in self.gh.items[7]["labels"] if x.startswith("factory:")))
		self.assertEqual("factory:building", next(x for x in self.gh.items[12]["labels"] if x.startswith("factory:")))

	def test_work_of_finds_the_branchs_item(self):
		self.gh.add_issue(number=13, labels=["factory:ready"])
		self.pr("factory:review", body="Closes #13\n\n<!-- factory:item=13 -->")
		link, title = notify.work_of(self.rig.tracker, self.rig.forge.get(ChangeId("7")))
		self.assertEqual((f"https://github.com/{self.rig.settings.repo}/issues/12", True), (link, title.startswith("#12:")))

	def test_needs_human_stops_both(self):
		self.moved(("factory:review",), "review", "needs-human", "factory:needs-human", "factory:needs-human")

	def test_needs_human_alerts_the_owner_once_for_the_PR_and_its_item(self):
		"""#30: the engine sends the alert, not a rule a bot can forget; one move of PR and item is one alert"""
		self.moved(("factory:review",), "review", "needs-human", "factory:needs-human", "factory:needs-human")
		self.assertEqual([("12", "review gave needs-human on PR #7")], self.rig.alerts)
		self.assertEqual([f"https://github.com/{self.rig.settings.repo}/issues/12"], [link for link, _ in self.rig.flags])

	def test_noship_and_needs_mouse_alert_too(self):
		for result in ("noship", "needs-mouse"):
			self.rig.reset()
			self.gh = self.rig.gh
			self.moved(("factory:qa",), "qa", result, "factory:needs-human", "factory:needs-human")
			self.assertEqual([("12", f"qa gave {result} on PR #7")], self.rig.alerts)

	def test_a_PR_without_an_item_alerts_with_its_own_number(self):
		self.pr("factory:review", body="no closing line here", branch="hotfix-thing")
		self.give("review", "needs-human")
		self.assertEqual([("7", "review gave needs-human on PR #7")], self.rig.alerts)

	def test_a_move_to_any_other_stage_sends_no_alert(self):
		for labels, station, result in ((("factory:review",), "review", "pass"), (("factory:qa",), "qa", "pass"),
				(("factory:review",), "review", "changes")):
			self.rig.reset()
			self.gh = self.rig.gh
			self.pr(*labels)
			self.assertEqual(0, self.give(station, result)[0], self.why)
			self.assertEqual([], self.rig.alerts, result)

	def test_noship_stops_both_and_the_log_keeps_the_word(self):
		self.moved(("factory:qa",), "qa", "noship", "factory:needs-human", "factory:needs-human")
		(line,) = self.results("noship")
		self.assertEqual("changes", line["outcome"])  # the run log's own table words it so (runlog.py), as before

	def test_a_PR_without_an_item_moves_alone(self):
		self.pr("factory:review", body="no closing line here", branch="hotfix-thing")
		self.assertEqual(0, self.give("review", "pass")[0])
		self.assertEqual("builder:sonnet,factory:building", self.labels(12))
		self.assertIn("factory:qa", self.gh.labels(7))

	def test_the_item_is_found_by_the_mark_before_a_closes_line(self):
		self.pr("factory:review", body="Closes #99\n\n<!-- factory:item=12 -->")
		self.give("review", "pass")
		self.assertIn("factory:qa", self.gh.labels(12))


class BranchItemTest(VerdictCase):
	"""#193: a hand-made `factory/<n>-…` branch whose number is no open issue."""

	def test_an_item_that_cannot_be_read_writes_nothing_and_logs_why(self):
		for result in ("pass", "changes", "needs-human", "noship"):
			with self.subTest(result):
				self.rig.reset()
				self.gh = self.rig.gh
				self.pr("factory:review", branch="factory/2026-12-cleanup", body="Tidies up.")
				self.assertEqual(1, self.give("review", result)[0])
				self.assertIn("could not read item 2026", self.why)
				self.assertEqual(("factory:review", []), (self.labels(7), self.gh.comments(7)))
				(line,) = self.rig.runs()
				self.assertEqual(("review", "pr#7", "item-unread", "stale"), tuple(line[k] for k in ("station", "ref", "result", "outcome")))
				self.assertIn("factory/2026-12-cleanup", line["note"])
				alerted = [number for number, _ in self.rig.alerts]
				self.assertEqual(["7"] if result in ("needs-human", "noship") else [], alerted)
				self.assertEqual([], self.rig.flags)  # the PR did not move to needs-human

	def not_an_item(self) -> list[int]:
		"""A closed issue and a pull request, whose numbers a branch may name."""
		self.gh.add_issue(number=20, labels=["factory:approved"], state="closed")
		self.gh.add_pr(number=21, labels=["factory:approved"], branch="factory/22-other")
		return [20, 21]

	def test_a_closed_issue_or_a_pull_request_is_no_item(self):
		for i in (0, 1):
			for result, stage in (("pass", "qa"), ("changes", "rework"), ("needs-human", "needs-human")):
				with self.subTest(i=i, result=result):
					self.rig.reset()
					self.gh = self.rig.gh
					n = self.not_an_item()[i]
					self.pr("factory:review", branch=f"factory/{n}-fix")
					self.assertEqual(0, self.give("review", result)[0], self.why)
					self.assertEqual((f"factory:{stage}", "factory:approved"), (self.labels(7), self.labels(n)))
					own = f"https://github.com/{self.rig.settings.repo}/pull/7"
					self.assertEqual([own] if result == "needs-human" else [], [link for link, _ in self.rig.flags])

	def test_a_branch_that_names_its_own_PR_moves_it_once(self):
		self.pr("factory:review", branch="factory/7-fix")
		self.assertEqual(0, self.give("review", "changes")[0], self.why)
		self.assertEqual("factory:rework", self.labels(7))

	def test_the_Navigator_is_not_given_a_closed_issue(self):
		n = self.not_an_item()[0]
		self.pr("factory:review", branch=f"factory/{n}-fix")
		self.earlier_changes(1)
		self.assertEqual(0, self.give("review", "changes")[0], self.why)
		self.assertNotIn("Issue: ", self.rig.handed[0][2])

	def test_a_flag_raised_before_the_issue_closed_or_after_it_comes_down(self):
		n = self.not_an_item()[0]
		self.pr("factory:needs-human", "qa:needs-mouse", "qa:mouse-ok", branch=f"factory/{n}-fix")
		mouse.claim(self.ctx, self.rig.forge, "7")
		self.assertEqual(0, self.give("qa", "pass")[0], self.why)
		web = f"https://github.com/{self.rig.settings.repo}"
		self.assertEqual([(f"{web}/issues/{n}", "approved"), (f"{web}/pull/7", "approved")], self.rig.lowered)


class RoundsTest(VerdictCase):
	def test_the_first_send_back_is_round_1_and_its_builder_fixes_it(self):
		self.pr("factory:review", "builder:sonnet")
		self.assertEqual((0, "PR=7 STATION=review VERDICT=changes ROUNDS=1\n"), self.give("review", "changes"))
		self.assertEqual("builder:sonnet,factory:rework", self.labels(7))
		self.assertEqual([], self.results("escalated"))

	def test_the_run_log_counts_only_the_send_backs_before_this_one(self):
		"""#27: the schema's `rounds` is "times through this step before", so a first send-back logs 0"""
		self.pr("factory:review", "builder:opus")
		self.give("review", "changes")
		self.assertEqual([0], [r["rounds"] for r in self.results("changes")])

	def config(self, **values: str) -> None:
		self.ctx = dataclasses.replace(self.ctx, cfg=config(FACTORY_REPO=self.rig.settings.repo, FACTORY_BASE="main", **values))

	def test_the_second_send_back_stops_the_PR_and_tells_the_Navigator_not_the_owner(self):
		self.pr("factory:review", "builder:opus")
		self.earlier_changes(1)
		self.assertEqual((0, "PR=7 STATION=review VERDICT=stuck ROUNDS=2\n"), self.give("review", "changes"))
		self.assertEqual("builder:opus,factory:needs-human", self.labels(7))
		self.assertEqual("builder:sonnet,factory:needs-human", self.labels(12))
		((bot, subject, body),) = self.rig.handed
		self.assertEqual(("Monica", "PR 7 came back 2 times"), (bot, subject))
		repo = f"https://github.com/{self.rig.settings.repo}"
		for part in (self.rig.settings.repo, f"{repo}/pull/7", f"{repo}/issues/12", self.rig.forge.comments("7")[-1].url):
			self.assertIn(part, body)
		self.assertEqual(([], []), (self.rig.alerts, self.rig.flags))
		(line,) = self.results("stuck:navigator")
		self.assertEqual(("needs-human", 1, "told Monica"), (line["outcome"], line["rounds"], line["note"]))

	def test_one_return_from_review_and_one_from_QA_count_as_two(self):
		self.pr("factory:qa", "builder:opus")
		self.earlier_changes(1)
		self.assertIn("VERDICT=stuck ROUNDS=2", self.give("qa", "changes")[1])
		self.assertEqual(1, len(self.rig.handed))

	def test_Sonnets_work_is_not_moved_to_Opus_the_Navigator_picks_the_builder(self):
		self.pr("factory:qa", "builder:sonnet")
		self.earlier_changes(1)
		self.give("qa", "changes")
		self.assertEqual("builder:sonnet,factory:needs-human", self.labels(7))
		self.assertEqual([], self.results("escalated"))

	def test_a_PR_the_Navigator_sent_to_rework_reaches_the_Navigator_again_on_its_next_return(self):
		self.pr("factory:review", "builder:opus")
		self.earlier_changes(1)
		self.give("review", "changes")
		self.rig.forge.set_stage("7", "review")
		self.assertIn("VERDICT=stuck ROUNDS=3", self.give("review", "changes")[1])
		self.assertEqual(["PR 7 came back 2 times", "PR 7 came back 3 times"], [subject for _, subject, _ in self.rig.handed])

	def test_the_same_verdict_again_is_stale_and_sends_no_second_message(self):
		self.pr("factory:review", "builder:opus")
		self.earlier_changes(1)
		self.give("review", "changes")
		self.assertEqual(1, self.give("review", "changes")[0])
		self.assertEqual((1, 2), (len(self.rig.handed), len(self.gh.comments(7))))

	def test_when_the_message_cannot_be_sent_the_owner_gets_the_alert_and_the_flag_and_the_log_says_why(self):
		self.pr("factory:review", "builder:opus")
		self.earlier_changes(1)
		self.rig.hand_over_fails = "orca orchestration send: There is no bot named Monica"
		self.assertEqual((0, "PR=7 STATION=review VERDICT=stuck ROUNDS=2\n"), self.give("review", "changes"))
		self.assertEqual(2, len(self.gh.comments(7)))  # the earlier return and this verdict, once
		((number, reason),) = self.rig.alerts
		self.assertEqual("12", number)
		self.assertIn("review sent PR #7 back 2 times, past the round limit", reason)
		self.assertEqual([f"https://github.com/{self.rig.settings.repo}/issues/12"], [link for link, _ in self.rig.flags])
		(line,) = self.results("stuck")
		self.assertIn("could not tell Monica: orca orchestration send: There is no bot named Monica", line["note"])

	def test_a_report_link_that_cannot_be_read_becomes_the_PRs_link(self):
		self.pr("factory:review", "builder:opus")
		self.earlier_changes(1)
		real, reads = self.rig.forge.comments, []

		def comments(id):
			reads.append(id)
			if len(reads) > 1:
				raise Unverified("offline")
			return real(id)
		with mock.patch.object(self.rig.forge, "comments", comments):
			self.assertEqual(0, self.give("review", "changes")[0])
		self.assertIn(f"Last report: https://github.com/{self.rig.settings.repo}/pull/7\n", self.rig.handed[0][2])

	def not_told(self, why: str) -> None:
		"""The second `changes` from review stopped the PR, the message was never sent, and the owner was alerted instead."""
		self.assertEqual((0, "PR=7 STATION=review VERDICT=stuck ROUNDS=2\n"), self.give("review", "changes"))
		self.assertEqual("builder:opus,factory:needs-human", self.labels(7))
		self.assertEqual((2, []), (len(self.gh.comments(7)), self.rig.handed))
		(line,) = self.results("stuck")
		self.assertEqual(f"could not tell Monica: {why}", line["note"])
		((number, reason),) = self.rig.alerts
		self.assertEqual("12", number)
		self.assertIn(why, reason)
		self.assertEqual(1, len(self.rig.flags))

	def test_reports_that_fail_to_read_in_any_way_leave_the_owner_alerted(self):
		self.pr("factory:review", "builder:opus")
		self.earlier_changes(1)
		answers = [self.rig.forge.comments("7")]
		with mock.patch.object(self.rig.forge, "comments", side_effect=lambda id: answers.pop() if answers else int("x")):
			self.not_told("ValueError: invalid literal for int() with base 10: 'x'")

	def test_an_issue_that_fails_to_read_in_any_way_leaves_the_owner_alerted_with_the_PRs_link(self):
		self.pr("factory:review", "builder:opus")
		self.earlier_changes(1)
		answers = [self.rig.tracker.get("12"), *[ValueError("bad JSON")] * 2]  # the read before the verdict is written works
		with mock.patch.object(self.rig.tracker, "get", side_effect=answers):
			self.not_told("ValueError: bad JSON")
		self.assertEqual([f"https://github.com/{self.rig.settings.repo}/pull/7"], [link for link, _ in self.rig.flags])
		self.assertIn("the alert for PR #7 links the PR, its issue could not be read: ValueError: bad JSON",
			(self.rig.ctx.logs / "errors.log").read_text(encoding="utf-8"))

	def test_the_bot_is_FACTORY_NAVIGATOR_BOT(self):
		self.pr("factory:review", "builder:opus")
		self.earlier_changes(1)
		self.config(FACTORY_NAVIGATOR_BOT="Ada")
		self.give("review", "changes")
		self.assertEqual(["Ada"], [bot for bot, _, _ in self.rig.handed])

	def test_a_limit_of_2_stops_on_the_third_return(self):
		self.pr("factory:review", "builder:sonnet")
		self.earlier_changes(1)
		self.config(FACTORY_MAX_ROUNDS="2")
		self.assertIn("VERDICT=changes ROUNDS=2", self.give("review", "changes")[1])
		self.assertEqual("builder:sonnet,factory:rework", self.labels(7))
		self.assertEqual([], self.rig.handed)
		self.rig.forge.set_stage("7", "review")
		self.assertIn("VERDICT=stuck ROUNDS=3", self.give("review", "changes")[1])
		self.assertEqual(1, len(self.rig.handed))

	def test_a_stop_by_the_run_that_borrowed_the_mouse_takes_the_owners_flag_down(self):
		"""The PR waited at needs-human for the owner's mouse; now it waits there for the Navigator."""
		self.pr("factory:needs-human", "qa:needs-mouse", "qa:mouse-ok")
		self.earlier_changes(1)
		mouse.claim(self.ctx, self.rig.forge, "7")
		self.give("qa", "changes")
		self.assertIn("factory:needs-human", self.gh.labels(7))
		self.assertNotIn("qa:needs-mouse", self.gh.labels(7))
		self.assertEqual([(f"https://github.com/{self.rig.settings.repo}/issues/12", "the Navigator")], self.rig.lowered)
		self.assertEqual(([], 1), (self.rig.alerts, len(self.rig.handed)))

	def test_a_pass_reports_the_rounds_so_far(self):
		self.pr("factory:qa")
		self.earlier_changes(2)
		self.assertIn("VERDICT=pass ROUNDS=2", self.give("qa", "pass")[1])

	def test_only_a_comment_that_opens_with_the_mark_is_a_round(self):
		"""A fix: the script counted a mark anywhere in a comment, so a comment quoting one added a round."""
		self.pr("factory:review", "builder:opus")
		self.earlier_changes(1)
		self.gh.add_comment(7, f"The Reviewer wrote <!-- factory:review:changes sha={'b' * 40} --> and I disagree.", author="acme")
		self.assertIn("ROUNDS=2", self.give("review", "changes")[1])

	def test_the_station_does_not_matter_for_the_count(self):
		self.pr("factory:qa", "builder:opus")
		self.gh.add_comment(7, mark("review", "changes"))
		self.gh.add_comment(7, mark("qa", "changes"))
		self.assertIn("ROUNDS=3", self.give("qa", "changes")[1])


class WhoseVerdictTest(VerdictCase):
	"""The earlier verdicts of the factory's account and of the owner count (GHSA-fgpg-4wf3-gv5w)."""

	def setUp(self):
		super().setUp()
		self.head = self.pr("factory:review", "builder:opus")

	def test_the_rounds_are_the_factorys_and_the_owners_send_backs(self):
		self.gh.add_comment(7, mark("review", "changes"), author="acme")
		for _ in range(3):
			self.gh.add_comment(7, mark("review", "changes"), author="visitor")
		self.assertEqual((0, "PR=7 STATION=review VERDICT=stuck ROUNDS=2\n"), self.give("review", "changes"))
		self.assertEqual("builder:opus,factory:needs-human", self.labels(7))
		self.assertEqual(["PR 7 came back 2 times"], [subject for _, subject, _ in self.rig.handed])

	def test_a_review_pass_skips_QA_only_after_the_factorys_own_QA_pass(self):
		self.gh.add_comment(7, mark("qa", "pass", self.head), author="visitor")
		self.give("review", "pass")
		self.assertEqual("builder:opus,factory:qa", self.labels(7))

	def test_with_the_factorys_account_unreadable_no_verdict_is_written(self):
		self.gh.fail("GET", "/user")
		self.assertEqual(1, self.give("review", "pass")[0])
		self.assertIn("account the factory runs as", self.why)
		self.assertEqual([], self.gh.comments(7))
		self.assertEqual("builder:opus,factory:review", self.labels(7))


class NeedsMouseTest(VerdictCase):
	def test_QA_marks_the_PR_as_waiting_for_the_mouse(self):
		self.pr("factory:qa")
		self.assertEqual(0, self.give("qa", "needs-mouse")[0])
		self.assertEqual("factory:needs-human,qa:needs-mouse", self.labels(7))
		self.assertEqual("builder:sonnet,factory:needs-human", self.labels(12))
		(line,) = self.results("needs-mouse")
		self.assertEqual("needs-human", line["outcome"])

	def test_nobody_else_may_give_it(self):
		self.pr("factory:review")
		self.assertEqual(1, self.give("review", "needs-mouse")[0])
		self.assertEqual("only QA may give needs-mouse", self.why)
		self.assertEqual([], self.gh.comments(7))


class MouseLoanVerdictTest(VerdictCase):
	"""#97: the QA run that holds the mouse for a PR waiting at needs-human gives it its verdict."""

	OTHER = "bot-qa-20260101T090000"

	def lend(self, run: str = "") -> None:
		"""PR 7 waits for the mouse; `run` (default: the run giving the verdicts) claims it for real."""
		self.pr("factory:needs-human", "qa:needs-mouse", "qa:mouse-ok")
		mouse.claim(as_run(self.rig.ctx, run) if run else self.ctx, self.rig.forge, "7")

	def test_pass_moves_the_PR_on_and_takes_the_mark_and_the_Needs_you_flag_down(self):
		self.lend()
		self.assertEqual(0, self.give("qa", "pass")[0])
		self.assertEqual("factory:approved", self.labels(7))
		self.assertEqual([(f"https://github.com/{self.rig.settings.repo}/issues/12", "approved")], self.rig.lowered)

	def test_changes_sends_it_to_rework(self):
		self.lend()
		self.assertEqual(0, self.give("qa", "changes")[0])
		self.assertEqual("factory:rework", self.labels(7))

	def test_noship_stops_it_and_drops_the_mark(self):
		self.lend()
		self.assertEqual(0, self.give("qa", "noship")[0])
		self.assertEqual("factory:needs-human", self.labels(7))

	def test_needs_mouse_again_keeps_the_mark_for_another_loan(self):
		self.lend()
		self.assertEqual(0, self.give("qa", "needs-mouse")[0])
		self.assertEqual("factory:needs-human,qa:needs-mouse", self.labels(7))

	def assert_refused_as_stale(self, result: str) -> None:
		self.assertEqual(1, self.give("qa", result)[0])
		self.assertIn("no longer qa", self.why)
		self.assertEqual("factory:needs-human,qa:needs-mouse", self.labels(7))
		self.assertEqual([], self.gh.comments(7))

	def test_a_run_that_does_not_hold_the_mouse_is_refused_as_stale_and_the_holder_keeps_it(self):
		self.lend(run=self.OTHER)
		for result in ("pass", "changes", "needs-human", "noship", "needs-mouse"):
			with self.subTest(result):
				self.assert_refused_as_stale(result)
				self.assertTrue(mouse.holds(as_run(self.rig.ctx, self.OTHER), "7"))

	def test_a_lock_that_names_no_run_does_not_make_this_run_the_holder(self):
		self.pr("factory:needs-human", "qa:needs-mouse")
		mouse.lock_dir(self.rig.ctx).mkdir()
		(mouse.lock_dir(self.rig.ctx) / "owner").write_text("pr#7 2026-01-01T00:00:00Z\n", encoding="utf-8")
		self.assert_refused_as_stale("pass")
		self.assertIsNotNone(mouse.holder(self.ctx))

	def test_the_verdict_frees_the_lock(self):
		self.lend()
		self.assertEqual(0, self.give("qa", "pass")[0])
		self.assertIsNone(mouse.holder(self.ctx))

	def test_a_step_that_fails_after_the_verdict_is_recorded_leaves_the_lock_free(self):
		self.lend()
		with mock.patch.object(self.rig.forge, "set_stage", side_effect=Unverified("no network")):
			with self.assertRaises(Unverified):
				self.give("qa", "pass")
		self.assertEqual(1, len(self.gh.comments(7)))
		self.assertIsNone(mouse.holder(self.ctx))

	def test_a_PR_moved_by_hand_is_refused_as_stale_and_the_lock_is_freed(self):
		self.lend()
		self.gh.items[7]["labels"] = ["factory:needs-human"]  # without QA's mark it no longer waits for the mouse
		self.assertEqual(1, self.give("qa", "pass")[0])
		self.assertIsNone(mouse.holder(self.ctx))

	def test_a_PR_that_cannot_be_read_keeps_the_lock(self):
		self.lend()
		self.gh.signed_out = True
		self.assertEqual(1, self.give("qa", "pass")[0])
		self.assertTrue(mouse.holds(self.ctx, "7"))


class MouseReleaseTest(VerdictCase):
	def hold(self, n: int, run: str = "") -> None:
		"""A run (default: the one giving the verdicts) claims the mouse for PR n, at qa while it does."""
		if n not in self.gh.items:
			self.gh.add_pr(number=n, labels=["factory:qa"])
		before = self.gh.items[n]["labels"]
		self.gh.items[n]["labels"] = ["factory:qa", "qa:mouse-ok"]
		mouse.claim(as_run(self.rig.ctx, run) if run else self.ctx, self.rig.forge, str(n))
		self.gh.items[n]["labels"] = before

	def held(self) -> bool:
		return mouse.lock_dir(self.rig.ctx).is_dir()

	def test_a_QA_verdict_releases_the_mouse_this_PR_holds(self):
		self.pr("factory:qa")
		self.hold(7)
		self.give("qa", "pass")
		self.assertFalse(self.held())
		self.assertEqual(["pr#7"], [r["ref"] for r in self.results("released")])

	def test_a_QA_verdict_leaves_the_mouse_another_PR_holds(self):
		self.pr("factory:qa")
		self.hold(8)
		self.assertEqual(0, self.give("qa", "pass")[0])
		self.assertTrue(self.held())

	def test_a_QA_verdict_leaves_the_mouse_another_run_holds_for_this_PR(self):
		self.pr("factory:qa")
		self.hold(7, run="bot-qa-20260101T090000")
		self.assertEqual(0, self.give("qa", "pass")[0])
		self.assertTrue(self.held())

	def test_a_Review_verdict_does_not_touch_the_mouse(self):
		self.pr("factory:review")
		self.hold(7)
		self.give("review", "pass")
		self.assertTrue(self.held())

	def test_with_no_lock_there_is_nothing_to_release(self):
		self.pr("factory:qa")
		self.assertEqual(0, self.give("qa", "pass")[0])
		self.assertEqual([], self.results("released"))


class OtherBaseTest(VerdictCase):
	"""#387: a verdict is on what the PR brings to the main branch, so a PR into another branch gets none."""

	def test_it_is_refused_with_both_names_and_the_way_out_and_nothing_is_written(self):
		self.pr("factory:review", "builder:sonnet")
		self.gh.items[7]["base"] = "release"
		for result in ("pass", "changes"):
			with self.subTest(result):
				self.assertEqual(1, self.give("review", result)[0])
				self.assertIn("'release', not 'main'", self.why)
				self.assertIn(f"gh pr edit 7 -R {self.rig.settings.repo} --base main", self.why)
		self.assertEqual([], self.gh.called("POST") + self.gh.called("DELETE"))
		self.assertEqual([], self.rig.runs())
		self.assertEqual("builder:sonnet,factory:review", self.labels(7))

	def test_a_verdict_reads_the_PR_once(self):
		self.pr("factory:qa")
		self.assertEqual(0, self.give("qa", "changes")[0], self.why)
		self.assertEqual(1, sum(path.endswith("/pulls/7") for method, path in self.gh.calls if method == "GET"))


class ReviewedShaTest(VerdictCase):
	"""#158: review and QA pass the commit they read when the run started; a verdict covers only that commit."""

	def setUp(self):
		super().setUp()
		self.start = self.pr("factory:review", "builder:sonnet")

	def test_a_commit_pushed_after_the_run_started_writes_nothing(self):
		"""a push between the start and the verdict: no comment, no label change, a stale-sha line"""
		now = self.gh.push(7)
		self.assertEqual(1, self.give("review", "pass", sha=self.start)[0])
		self.assertEqual([], self.gh.comments(7))
		self.assertEqual("builder:sonnet,factory:review", self.labels(7))
		self.assertEqual("builder:sonnet,factory:building", self.labels(12))
		(stale,) = self.results("stale-sha")
		self.assertEqual(("review", "pr#7", f"checked {self.start[:12]}, HEAD is now {now[:12]}"),
			(stale["station"], stale["ref"], stale["note"]))
		self.assertEqual(f"PR #7: this run checked {self.start[:12]} but HEAD is now {now[:12]}. No verdict written; the PR "
			"keeps its stage and is checked again on the new HEAD. Stopping this run.", self.why)

	def test_QA_is_held_to_its_commit_too(self):
		self.gh.items[7]["labels"] = ["factory:qa"]
		self.gh.push(7)
		self.assertEqual(1, self.give("qa", "pass", sha=self.start)[0])
		self.assertEqual([], self.gh.comments(7))
		self.assertEqual(1, len(self.results("stale-sha")))

	def test_the_same_commit_at_the_start_and_at_the_verdict_works_as_before(self):
		self.assertEqual(0, self.give("review", "pass", sha=self.start)[0], self.why)
		(got,) = verdicts_in(self.rig.forge.comments("7"))
		self.assertEqual(("review", "pass", self.start), (got.station, got.result, got.sha))
		self.assertEqual("builder:sonnet,factory:qa", self.labels(7))

	def test_a_missing_or_malformed_SHA_writes_nothing(self):
		for station in ("review", "qa"):
			for sha in (None, "", "abc123", self.start.upper(), self.start + "0"):
				with self.subTest(station=station, sha=sha):
					self.assertEqual(1, self.give(station, "pass", sha=sha)[0])
					self.assertIn("No verdict written", self.why)
		self.assertEqual([], self.gh.comments(7))
		self.assertEqual("builder:sonnet,factory:review", self.labels(7))
		self.assertEqual([], self.rig.runs())

	def test_a_design_verdict_needs_no_SHA(self):
		self.gh.items[7]["labels"] = ["factory:design"]
		self.assertEqual(0, self.give("design", "pass", sha=None)[0], self.why)


class StaleShaMouseTest(VerdictCase):
	"""A QA verdict refused because HEAD moved still ends the QA run: the mouse is released, and a used loan is told."""

	def hold(self) -> str:
		start = self.pr("factory:needs-human", "qa:needs-mouse", "qa:mouse-ok")
		mouse.claim(self.ctx, self.rig.forge, "7")
		return start

	def test_a_refused_QA_verdict_releases_the_mouse(self):
		start = self.hold()
		self.gh.push(7)
		self.assertEqual(1, self.give("qa", "pass", sha=start)[0])
		self.assertFalse(mouse.lock_dir(self.rig.ctx).is_dir())

	def test_the_owner_is_told_on_the_PR_that_the_loan_is_used_up(self):
		start = self.hold()
		now = self.gh.push(7)
		self.give("qa", "pass", sha=start)
		(told,) = self.gh.comments(7)
		self.assertEqual([], verdicts_in(self.rig.forge.comments("7")))
		self.assertIn(f"on {start[:12]}", told)
		self.assertIn(f"moved to {now[:12]}", told)
		self.assertIn("add `qa:mouse-ok` again", told)
		self.assertEqual("factory:needs-human,qa:needs-mouse", self.labels(7))

	def test_without_a_loan_nobody_is_told(self):
		start = self.pr("factory:qa")
		self.gh.push(7)
		self.give("qa", "pass", sha=start)
		self.assertEqual([], self.gh.comments(7))

	def test_a_missing_SHA_keeps_the_mouse_for_the_retry(self):
		self.hold()
		self.assertEqual(1, self.give("qa", "pass", sha=None)[0])
		self.assertTrue(mouse.lock_dir(self.rig.ctx).is_dir())


class LostLeaseTest(VerdictCase):
	"""#229: a run whose station's lease another run holds now cannot write its verdict."""

	def setUp(self):
		super().setUp()
		self.addCleanup(host.remove_tree, self.rig.ctx.state_dir / "nhip")
		self.pr("factory:qa", "builder:sonnet")
		self.state = self.ctx.state_dir
		lease.record_chat(self.state, "old", "qa:1000")
		lease.record_chat(self.state, "new", "qa:2000")
		lease.write(self.state, "qa", 2000, 2000, "auto-2", "codex")

	def give_in(self, chat: str, result: str = "pass") -> int:
		with in_chat(chat):
			return self.give("qa", result)[0]

	def test_of_two_runs_only_the_holders_verdict_is_written(self):
		for first, second in (("old", "new"), ("new", "old")):
			with self.subTest(first=first):
				self.rig.reset()
				self.gh = self.rig.gh
				self.pr("factory:qa", "builder:sonnet")
				self.assertEqual({"old": 1, "new": 0}, {chat: self.give_in(chat, "changes") for chat in (first, second)})
				self.assertEqual(1, len(self.gh.comments(7)))
				(line,) = self.results("lease-lost")
				self.assertEqual(("qa", "pr#7", "skipped"), (line["station"], line["ref"], line["outcome"]))

	def test_a_refusal_says_why_and_writes_nothing(self):
		self.assertEqual(1, self.give_in("old"))
		self.assertIn("another run", self.why)
		self.assertIn("NO_REPLY", self.why)
		self.assertEqual([], self.gh.comments(7))
		self.assertEqual("builder:sonnet,factory:qa", self.labels(7))
		self.assertEqual("builder:sonnet,factory:building", self.labels(12))

	def test_a_released_lease_nobody_took_since_does_not_stop_the_verdict(self):
		lease.done(self.state, lease.Token("qa", 2000))
		self.assertEqual(0, self.give_in("old"))

	def test_a_run_without_a_lease_gives_its_verdict(self):
		for chat in ("", "by-hand"):  # a terminal, and a chat that never started with a lease
			with self.subTest(chat=chat):
				self.gh.items[7]["labels"] = ["factory:qa"]
				self.assertEqual(0, self.give_in(chat))

	def test_a_lease_that_cannot_be_read_does_not_stop_the_verdict(self):
		lease.path(self.state, "qa").write_text("not a lease", encoding="utf-8")
		self.assertEqual(0, self.give_in("old"))

	def test_a_refused_run_gives_back_the_mouse_it_holds_and_no_other(self):
		for run, held_after in (("bot-qa-20260101T000000", False), ("bot-qa-20260101T090000", True)):
			with self.subTest(run=run):
				self.gh.items[7]["labels"] = ["factory:qa", "qa:mouse-ok"]
				mouse.claim(as_run(self.rig.ctx, run), self.rig.forge, "7")
				self.assertEqual(1, self.give_in("old"))
				self.assertEqual(held_after, mouse.lock_dir(self.rig.ctx).is_dir())


class QaAlreadyPassedTest(VerdictCase):
	"""A review pass on a commit QA has already passed goes straight to approved: QA does not run twice on it."""

	def test_review_passing_the_commit_QA_passed_approves_it(self):
		head = self.pr("factory:review")
		self.gh.add_comment(7, mark("qa", "pass", head))
		self.assertEqual(0, self.give("review", "pass")[0], self.why)
		self.assertEqual("factory:approved", self.labels(7))
		self.assertIn("factory:approved", self.gh.labels(12))

	def test_a_commit_QA_rejected_after_passing_it_still_goes_to_QA(self):
		head = self.pr("factory:review")
		self.gh.add_comment(7, mark("qa", "pass", head))
		self.gh.add_comment(7, mark("qa", "noship", head))
		self.give("review", "pass")
		self.assertEqual("factory:qa", self.labels(7))

	def test_a_QA_pass_on_another_commit_still_goes_to_QA(self):
		self.pr("factory:review")
		self.gh.add_comment(7, mark("qa", "pass", self.gh.new_sha()))
		self.give("review", "pass")
		self.assertEqual("factory:qa", self.labels(7))


class ProtectedTest(VerdictCase):
	"""#160: a pass that would approve a PR with protected files leaves it to the owner."""
	PATHS = "tools/dev/verify.sh test.sh .github/"

	def last_pass(self, *files, paths: str = PATHS, station: str = "qa") -> str:
		"""QA's pass on a PR with these files; returns the commit."""
		self.ctx = dataclasses.replace(self.ctx, cfg=config(FACTORY_REPO=self.rig.settings.repo, FACTORY_BASE="main", FACTORY_PROTECTED_PATHS=paths))
		head = self.pr(f"factory:{station}")
		self.gh.items[7]["files"] = [f if isinstance(f, dict) else {"filename": f} for f in files]
		self.assertEqual(0, self.give(station, "pass")[0], self.why)
		return head

	def assert_held(self, why: str) -> None:
		self.assertEqual("factory:needs-human", self.labels(7))
		((_, reason),) = self.rig.alerts
		self.assertIn(why, reason)
		self.assertIn(why, self.gh.comments(7)[-1])

	def test_a_listed_file_or_folder_waits_for_the_owner_with_the_files_named(self):
		head = self.last_pass("a.py", ".github/workflows/verify.yml", "test.sh")
		self.assert_held("it changes protected files: `.github/workflows/verify.yml`, `test.sh`.")
		self.assertNotIn("a.py", self.gh.comments(7)[-1])
		self.assertEqual([f"May PR #7 be merged as it was checked at {head[:12]}?"], self.rig.asks)
		self.assertEqual([("https://github.com/acme/app/pull/7", "PR #7: PR 7")], self.rig.flags)
		(got,) = verdicts_in(self.rig.forge.comments("7"))
		self.assertEqual(("pass", head), (got.result, got.sha))
		self.assertEqual([("qa", "pass"), ("stage", "needs-human")], [(r["station"], r["result"]) for r in self.rig.runs()])

	def test_a_file_that_only_looks_like_a_listed_one_is_approved_as_before(self):
		self.last_pass("lines/dev/tests/digest-test.sh", "docs/test.sh", ".github-notes/a.md")
		self.assertEqual(("factory:approved", []), (self.labels(7), self.rig.alerts))

	def test_a_protected_file_that_was_renamed_away_or_written_in_other_letters_counts(self):
		for file in ({"filename": "old.sh", "previous_filename": "test.sh"}, "Test.sh"):
			with self.subTest(file):
				self.setUp()
				self.last_pass(file)
				self.assertEqual("factory:needs-human", self.labels(7))

	def test_a_file_list_that_cannot_be_read_waits_for_the_owner(self):
		self.enterContext(mock.patch("line.protected.time.sleep"))
		self.gh.fail("GET", "/pulls/7/files")
		self.last_pass("a.py")
		self.assert_held("the list of files it changes could not be read")

	def test_one_failed_read_of_the_files_does_not_ask_the_owner(self):
		self.enterContext(mock.patch("line.protected.time.sleep"))
		self.gh.fail("GET", "/pulls/7/files", times=1)
		self.last_pass("a.py")
		self.assertEqual(("factory:approved", []), (self.labels(7), self.rig.alerts))

	def test_an_empty_setting_holds_nothing_and_reads_no_list(self):
		self.gh.fail("GET", "/pulls/7/files")
		self.last_pass("test.sh", paths="")
		self.assertEqual("factory:approved", self.labels(7))

	def test_a_review_pass_is_not_the_last_one(self):
		self.last_pass("test.sh", station="review")
		self.assertEqual(("factory:qa", []), (self.labels(7), self.rig.alerts))

	def test_a_commit_the_owner_approved_is_not_asked_about_again(self):
		head = self.last_pass("test.sh")
		self.rig.answers = {self.rig.asks[0]: ["Approve"]}
		self.gh.items[7]["labels"] = ["factory:review"]
		self.assertEqual(0, self.give("review", "pass", sha=head)[0], self.why)
		self.assertEqual("factory:approved", self.labels(7))


class UsageTest(VerdictCase):
	def test_a_wrong_command_line_is_a_usage_error(self):
		for args in ([], ["7", "qa"], ["7", "qa", "pass", "r.md", "a" * 40, "x"], ["7", "", "pass"]):
			with self.assertRaises(Usage):
				verdict.run(self.rig.ctx, self.rig.tracker, self.rig.forge, args)


if __name__ == "__main__":
	unittest.main()
