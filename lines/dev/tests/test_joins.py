"""has-review, `next-pr review` and cannot-join (#366): a PR that conflicts with main is joined before its review. Real git
conflicts against a real origin, over the GitHub fake."""
from __future__ import annotations

import contextlib
import io
import threading
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

import test_ship
from factory import awake, host, runlog
from factory.errors import Die, Usage
from factory.ports import Refused, Unverified, verdicts_in
from line import cannot_join, claim, comments, digest, has_review, joins, next_pr, recover, ws
from fakes import FakeOrca
from linerig import as_run
from test_ship import History

NOW = datetime(2026, 12, 29, 12, 0, 0, tzinfo=timezone.utc)
HOUR = timedelta(hours=1)
SLOT = timedelta(minutes=30)
CONFLICTING, CLEAN = range(1, 9), range(11, 14)  # PR numbers with a commit of their own; PR n is of issue 100 + n


class JoinsCase(unittest.TestCase):
	@classmethod
	def setUpClass(cls):
		test_ship.setUpModule()  # History builds on its rig
		cls.rig = test_ship.RIG
		h = History()
		old = h.commit("base", "M0", {"a.txt": "0\n", "b.txt": "0\n"})
		main = h.commit("base", "M1", {"a.txt": "main\n"}, old)
		marks = {n: h.commit(f"pr{n}", f"P{n}", {"a.txt": f"{n}\n", f"new{n}.txt": "x\n"}, old) for n in CONFLICTING}
		marks |= {n: h.commit(f"pr{n}", f"P{n}", {f"new{n}.txt": "x\n"}, old) for n in CLEAN}
		again = {n: h.commit(f"pr{n}", f"P{n} again", {f"new{n}.txt": "y\n"}, marks[n]) for n in CONFLICTING}
		third = {n: h.commit(f"pr{n}", f"P{n} third", {f"new{n}.txt": "z\n"}, again[n]) for n in CONFLICTING}
		sha = h.write(cls.rig)
		cls.main = sha[main]
		cls.sha, cls.again, cls.third = ({n: sha[m] for n, m in of.items()} for of in (marks, again, third))
		cls.rig.git("push", "-q", "--force", "origin", f"{cls.main}:refs/heads/main")
		cls.run_ctx = as_run(cls.rig.ctx, "bot-reviewer-20261229T120000")
		cls.rig.git("worktree", "add", "-q", "--detach", str(cls.run_ctx.repo_root))

	@classmethod
	def tearDownClass(cls):
		test_ship.tearDownModule()

	def setUp(self):
		self.rig.reset()
		self.gh, self.ctx, self.now = self.rig.gh, self.rig.ctx, NOW
		awake.clear(self.ctx.state_dir)
		patch = mock.patch.object(ws, "show")  # it asks the real Orca
		patch.start()
		self.addCleanup(patch.stop)

	def pr(self, *numbers: int, stage: str = "review", lane: str = "builder:opus", branch: str = "") -> None:
		for n in numbers:
			self.gh.add_issue(number=100 + n, labels=[f"factory:{stage}"])
			self.gh.add_pr(number=n, labels=[f"factory:{stage}", *([lane] if lane else [])], sha=self.sha[n],
				branch=branch or f"factory/{100 + n}-work")

	def has_review(self) -> bool:
		return has_review.run(self.ctx, self.rig.tracker, self.rig.forge, [], self.now) == 0

	def next_pr(self, in_run: bool = False) -> str:
		out = io.StringIO()
		with contextlib.redirect_stdout(out):
			next_pr.run(self.run_ctx if in_run else self.ctx, self.rig.tracker, self.rig.forge, ["review"])
		return out.getvalue().strip()

	def log(self, station: str, ref: str, result: str, note: str = "", ago: timedelta = timedelta()) -> None:
		runlog.append(self.ctx, station, ref, result, "0", note, self.now - ago)

	def joined(self, n: int, ago: timedelta = timedelta(), sha: str = "") -> None:
		self.log("stage", f"pr#{n}", joins.JOIN, f"{sha or 'e' * 40} conflicts", ago)

	def back(self, n: int, sha: str) -> None:
		"""The builder is done with the PR: at review again, with a new HEAD."""
		self.stage(n, "review")
		self.gh.items[n]["head_sha"] = sha

	def stage(self, n: int, stage: str) -> None:
		self.gh.items[n]["labels"] = [f"factory:{stage}", "builder:opus"]
		self.gh.items[100 + n]["labels"] = [f"factory:{stage}"]

	def stages(self, *numbers: int) -> list[str]:
		return [next(x for x in self.gh.labels(n) if x.startswith("factory:")).removeprefix("factory:") for n in numbers]

	def results(self) -> list[tuple[str, str]]:
		return [(r["ref"], r["result"]) for r in self.rig.runs()]


class HasReviewTest(JoinsCase):
	def test_the_conflicting_pr_goes_to_rework_with_its_files_and_the_clean_one_is_reviewed(self):
		self.pr(1, 11)
		self.assertTrue(self.has_review())
		self.assertEqual(["rework", "building", "review", "review"], self.stages(1, 101, 11, 111))
		(comment,) = self.gh.comments(1)
		self.assertTrue(comment.startswith("### join · merge `main`, nothing else\n"))
		self.assertIn("not a failed round", comment)
		self.assertIn("- `a.txt`", comment)
		self.assertNotIn("new1.txt", comment)
		(line,) = self.rig.runs()
		self.assertEqual(("stage", "pr#1", "rework:join", "moved", "build"), tuple(line[k] for k in ("station", "ref", "result", "outcome", "place")))
		self.assertTrue(line["note"].startswith(self.sha[1] + " "))
		self.assertEqual("11", self.next_pr())

	def test_the_builder_claims_the_join_and_reads_its_comment(self):
		self.pr(1, 11)
		self.has_review()
		self.assertEqual("1", claim.claim(self.ctx, self.rig.tracker, self.rig.forge, "opus").pr)
		out = io.StringIO()
		with contextlib.redirect_stdout(out):
			comments.run(self.ctx, self.rig.tracker, self.rig.forge, ["pr", "1"])
		self.assertIn(has_review.HEADLINE, out.getvalue())

	def test_a_join_is_no_send_back_and_no_verdict(self):
		self.pr(1, 11)
		self.gh.add_comment(1, f"<!-- factory:review:changes sha={self.sha[1]} -->\n### review · changes")
		before = verdicts_in(self.rig.forge.comments("1"))
		self.has_review()
		self.assertEqual(before, verdicts_in(self.rig.forge.comments("1")))

	def test_a_clean_pr_first_moves_nothing_behind_it(self):
		self.pr(1, 11)
		self.gh.items[111]["labels"].append("priority:high")
		self.assertTrue(self.has_review())
		self.assertEqual((["review"], []), (self.stages(1), self.results()))

	def test_an_empty_queue_is_no_work_and_an_unreadable_one_an_error(self):
		self.assertFalse(self.has_review())
		self.gh.fail("GET", "/pulls")
		with self.assertRaises(Unverified):
			self.has_review()

	def test_three_on_their_way_until_one_is_reviewed(self):
		self.pr(1, 2, 3, 4, 5, 11)
		self.assertTrue(self.has_review())
		self.assertEqual(["rework"] * 3 + ["review"] * 3, self.stages(1, 2, 3, 4, 5, 11))
		self.stage(2, "building")
		self.back(3, self.sha[12])  # joined, not yet reviewed: it still counts
		self.gh.items[104]["labels"].append("priority:high")  # PR 4 comes before PR 3
		self.assertTrue(self.has_review())
		self.assertEqual(["review"], self.stages(4))
		self.log("review", "pr#3", "pass")
		self.stage(3, "qa")
		self.assertTrue(self.has_review())
		self.assertEqual(["rework", "review"], self.stages(4, 5))

	def test_a_place_is_free_again_after_24_hours(self):
		self.pr(1, 2, 3, stage="building")
		self.pr(4, 11)
		for n in (1, 2, 3):
			self.joined(n, ago=23 * HOUR)
		self.has_review()
		self.assertEqual(["review"], self.stages(4))
		self.now += 2 * HOUR
		self.has_review()
		self.assertEqual(["rework"], self.stages(4))

	def test_a_pr_is_joined_twice_and_then_reviewed_as_it_is(self):
		self.pr(1, 11)
		self.has_review()
		self.back(1, self.again[1])
		self.has_review()
		self.assertEqual(["rework"], self.stages(1))
		self.back(1, self.third[1])
		self.assertTrue(self.has_review())
		self.assertEqual((["review"], "1", 2), (self.stages(1), self.next_pr(), len(self.gh.comments(1))))
		self.log("review", "pr#1", "changes")  # the next round may be joined again
		self.assertEqual("11", self.next_pr())

	def test_a_second_join_goes_out_at_the_limit(self):
		self.pr(1, 11)
		self.pr(2, 3, stage="rework")
		for n in (1, 2, 3):
			self.joined(n, ago=HOUR)
		self.has_review()
		self.assertEqual(["rework"], self.stages(1))

	def test_the_same_head_gets_no_second_line_or_comment(self):
		self.pr(1, 11)
		self.has_review()
		self.log("review", "pr#1", "pass")  # whatever happened to it since
		self.back(1, self.sha[1])
		self.assertTrue(self.has_review())
		self.assertEqual((["review"], "1"), (self.stages(1), self.next_pr()))
		self.assertEqual((1, 1), (len(self.gh.comments(1)), self.results().count(("pr#1", "rework:join"))))

	def test_a_pr_no_builder_could_take_is_reviewed(self):
		for how in ({"lane": ""}, {"lane": "builder:haiku"}, {"branch": "owner/by-hand"}):
			with self.subTest(how):
				self.rig.reset()
				self.gh = self.rig.gh
				self.pr(1, **how)
				self.pr(11)
				self.assertTrue(self.has_review())
				self.assertEqual((["review"], "1"), (self.stages(1), self.next_pr()))

	def test_with_a_stopped_builder_the_station_waits_once_and_then_reviews_in_every_slot(self):
		self.pr(1, 2, 3, 4, 5)
		self.assertFalse(self.has_review())
		self.assertEqual((["rework"] * 3, ("-", "joins-wait")), (self.stages(1, 2, 3), self.results()[-1]))
		for n in (4, 5):
			self.now += SLOT
			self.assertTrue(self.has_review())
			self.assertEqual(str(n), self.next_pr())
			self.log("review", f"pr#{n}", "pass")
			self.stage(n, "qa")

	def test_it_waits_once_for_a_join_sent_beside_a_review(self):
		self.pr(1, 11)
		self.assertTrue(self.has_review())
		self.stage(11, "qa")
		self.pr(2)
		self.log("review", "pr#2", "picked")  # so it cannot be sent, and nothing in the queue is ready
		self.assertEqual([False, True, True], [self.has_review() for _ in range(3)])

	def test_a_red_main_sends_nothing_and_a_check_still_running_does(self):
		for conclusion, stage, lines in (("FAILURE", "review", []), (None, "rework", [("pr#1", "rework:join")])):
			with self.subTest(conclusion):
				self.rig.reset()
				self.gh = self.rig.gh
				self.gh.protected = ["verify"]
				self.gh.add_check_run(self.main, "verify", conclusion)
				self.pr(1, 11)
				self.assertTrue(self.has_review())
				self.assertEqual(([stage], lines), (self.stages(1), self.results()))

	def test_unreadable_checks_send_nothing_and_leave_one_line(self):
		self.gh.graphql_errors = True
		self.pr(1, 2, 11)
		self.assertTrue(self.has_review())
		self.assertEqual((["review", "review"], [("-", "join-unknown")]), (self.stages(1, 2), self.results()))

	def test_whatever_cannot_be_read_stops_no_review_and_moves_nothing(self):
		for target, name, error in ((host, "fetch_base", host.GitError("no network")), (joins.lanes, "staffed", ValueError("stations.tsv:3")),
				(runlog, "read", UnicodeDecodeError("utf-8", b"x", 0, 1, "bad"))):
			with self.subTest(name):
				self.rig.reset()
				self.gh = self.rig.gh
				self.pr(1, 11)
				with mock.patch.object(target, name, side_effect=error):
					self.assertEqual((True, "1"), (self.has_review(), self.next_pr()))
				self.assertEqual((["review"], [("-", "join-unknown")]), (self.stages(1), self.results()))

	def test_a_pr_that_cannot_be_read_again_is_not_moved(self):
		self.pr(1, 11)
		self.gh.fail("GET", "/pulls/1")
		self.assertTrue(self.has_review())
		self.assertEqual((["review"], [("-", "join-unknown")]), (self.stages(1), self.results()))

	def test_a_head_only_origin_has_is_fetched_and_one_nobody_has_is_reviewed(self):
		remote = self.rig.remote
		tree = self.rig.git("rev-parse", f"{self.sha[1]}^{{tree}}").strip()
		self.rig.git("push", "-q", "origin", f"{self.sha[1]}:refs/heads/one")
		parent = self.rig.git("rev-parse", f"{self.sha[1]}^").strip()
		far = self.rig.repo.git("commit-tree", tree, "-p", parent, "-m", "only on origin", cwd=remote).strip()
		self.rig.repo.git("update-ref", "refs/pull/1/head", far, cwd=remote)
		self.pr(1, 2, 11)
		self.gh.items[1]["head_sha"] = far
		self.gh.items[2]["head_sha"] = "d" * 40  # fails the fetch of both; PR 1 is fetched alone
		self.assertTrue(self.has_review())
		self.assertEqual((["rework", "review"], [("pr#1", "rework:join"), ("pr#2", "join-unknown")]), (self.stages(1, 2), self.results()))
		self.assertEqual("2", self.next_pr())

	def test_a_write_that_is_refused_leaves_one_line_at_most_one_comment_and_the_review(self):
		"""Killed after a step is the same as refused at the next."""
		for name, error, lines, said in (("append", OSError("disk full"), 0, 0), ("comment", Refused("403"), 1, 0), ("set_stage", Refused("403"), 1, 1)):
			with self.subTest(name):
				self.rig.reset()
				self.gh = self.rig.gh
				self.pr(1, 11)
				with mock.patch.object(runlog if name == "append" else self.rig.forge, name, side_effect=error):
					self.assertTrue(self.has_review())
				self.assertEqual((["review"], lines, said), (self.stages(1), self.results().count(("pr#1", "rework:join")), len(self.gh.comments(1))))
				if lines:
					self.assertTrue(self.has_review())
					self.assertEqual((lines, said, "1"), (self.results().count(("pr#1", "rework:join")), len(self.gh.comments(1)), self.next_pr()))

	def test_a_pr_that_moved_or_got_a_commit_in_between_stays_where_it_is(self):
		for change in ({"labels": ["factory:needs-human"]}, {"head_sha": "c" * 40}):
			with self.subTest(change):
				self.rig.reset()
				self.gh = self.rig.gh
				self.pr(1, 11)
				listed = self.rig.forge.query()
				self.gh.items[1].update(change)
				with mock.patch.object(self.rig.forge, "query", return_value=listed):
					self.assertTrue(self.has_review())
				self.assertEqual(([], []), (self.results(), self.gh.comments(1)))

	def test_an_issue_that_cannot_be_moved_does_not_start_a_review_of_an_empty_queue(self):
		self.pr(1)
		self.gh.fail("POST", "/issues/101/labels")
		self.assertFalse(self.has_review())
		self.assertEqual((["rework"], ["rework:join", "join-unknown", "joins-wait"]), (self.stages(1), [r for _, r in self.results()]))

	def test_every_review_verdict_ends_the_count_of_joins(self):
		for result in ("pass", "changes", "needs-human", "noship", "stuck", "stuck:navigator"):
			with self.subTest(result):
				self.rig.reset()
				self.joined(1)
				self.log("review", "pr#1", result)
				self.assertEqual({}, joins.history(self.ctx).joins)

	def test_a_long_list_of_files_is_cut(self):
		text = has_review._comment([f"f{n}.txt" for n in range(23)])
		self.assertIn("- `f19.txt`\n- and 3 more", text)
		self.assertNotIn("f20.txt", text)

	def test_a_wrong_command_line_is_a_usage_error(self):
		with self.assertRaises(Usage):
			has_review.run(self.ctx, self.rig.tracker, self.rig.forge, ["1"])


class PickedTest(JoinsCase):
	def test_a_picked_pr_stays_until_its_verdict_or_the_time_limit(self):
		for since, stage in ((None, "review"), ("stale", "rework"), ("stale-sha", "rework"), ("changes", "rework"), ("lease-lost", "review")):
			with self.subTest(since):
				self.rig.reset()
				self.gh = self.rig.gh
				self.pr(1, 11)
				self.log("review", "pr#1", "picked", ago=HOUR)
				if since:
					self.log("review", "pr#1", since)
				self.assertTrue(self.has_review())
				self.assertEqual([stage], self.stages(1))

	def test_the_time_limit_counts_from_the_computer_s_return(self):
		self.pr(1, 11)
		self.log("review", "pr#1", "picked", ago=3 * HOUR)
		(self.ctx.state_dir / "nhip").mkdir(exist_ok=True)
		start = int(self.now.timestamp())
		for minutes in (200, 20, 10, 0):  # off for three hours, back 20 minutes ago
			awake.beat(self.ctx.state_dir, start - minutes * 60, self.fail)
		self.has_review()
		self.assertEqual(["review"], self.stages(1))
		awake.clear(self.ctx.state_dir)
		self.has_review()
		self.assertEqual(["rework"], self.stages(1))

	def test_a_review_run_notes_its_pick_and_anyone_else_writes_nothing(self):
		self.pr(1, 2, 11)
		self.assertEqual("11", self.next_pr())
		self.assertEqual((["review", "review"], []), (self.stages(1, 2), self.results()))
		self.assertEqual("11", self.next_pr(in_run=True))
		(line,) = self.rig.runs()
		self.assertEqual(("review", "pr#11", "picked"), (line["station"], line["ref"], line["result"]))

	def test_with_only_conflicting_prs_the_run_gets_the_first(self):
		self.pr(1, 2)
		self.assertEqual("1", self.next_pr(in_run=True))

	def test_a_pick_that_cannot_be_noted_still_gets_its_pr(self):
		self.pr(1)
		with mock.patch.object(runlog, "append", side_effect=OSError("disk full")), contextlib.redirect_stderr(io.StringIO()):
			self.assertEqual("1", self.next_pr(in_run=True))

	def test_a_lock_that_cannot_be_opened_stops_no_review(self):
		self.pr(1, 11)
		with mock.patch.object(host, "lock", side_effect=PermissionError("in use")), contextlib.redirect_stderr(io.StringIO()):
			self.assertEqual((True, "11"), (self.has_review(), self.next_pr(in_run=True)))
		self.assertEqual(["review"], self.stages(1))

	def test_a_busy_queue_moves_nothing_and_holds_up_no_run_for_ever(self):
		self.pr(1, 11)
		with host.lock(joins.queue_lock(self.ctx)) as held, mock.patch.object(next_pr, "PICK_WAIT", 0.1):
			self.assertTrue(held)
			self.assertTrue(self.has_review())
			self.assertEqual(["review"], self.stages(1))
			self.assertEqual("11", self.next_pr(in_run=True))

	def test_a_run_that_picks_while_has_review_moves_a_pr_does_not_get_that_one(self):
		"""The run waits for the lock, so it reads the queue after the move; without the lock it would pick PR 1."""
		self.pr(1)
		got, comment = [], self.rig.forge.comment
		picker = threading.Thread(target=lambda: got.append(next_pr._pick_in_run(self.run_ctx, self.rig.tracker, self.rig.forge, "")))

		def pick_meanwhile(id, text):
			picker.start()
			picker.join(1)
			comment(id, text)
		with mock.patch.object(self.rig.forge, "comment", pick_meanwhile):
			self.assertFalse(self.has_review())
		picker.join(30)
		self.assertEqual(([None], ["rework"]), (got, self.stages(1)))


class CannotJoinTest(JoinsCase):
	def give(self, text: str = "Both rewrite a.txt.") -> None:
		report = self.rig.repo.tmp / "why.md"
		report.write_text(text, encoding="utf-8")
		with contextlib.redirect_stdout(io.StringIO()):
			cannot_join.run(self.ctx, self.rig.tracker, self.rig.forge, ["1", str(report)])

	def test_the_navigator_hears_of_it_and_the_owner_does_not(self):
		self.pr(1, stage="building")
		self.give()
		self.assertEqual(["needs-human", "needs-human"], self.stages(1, 101))
		self.assertIn("Both rewrite a.txt.", self.gh.comments(1)[0])
		((bot, _, body),) = self.rig.handed
		self.assertEqual("Monica", bot)
		self.assertIn("/pull/1", body)
		self.assertEqual([], self.rig.alerts)
		told = digest.build(self.ctx, self.rig.tracker, self.rig.forge, "2026-01-01T00:00:00Z", "today")
		self.assertIn("- PR #1 ", told.split("**Waiting on the Navigator**")[1].split("**In the pipeline**")[0])

	def test_the_owner_is_alerted_only_when_the_message_cannot_be_sent(self):
		self.pr(1, stage="building")
		self.rig.hand_over_fails = "Orca is closed"
		self.give()
		self.assertEqual((["needs-human", "needs-human"], 1), (self.stages(1, 101), len(self.rig.alerts)))
		self.assertEqual([("pr#1", "stuck")], self.results())

	def test_the_navigator_also_hears_of_an_issue_that_did_not_move(self):
		self.pr(1, stage="building")
		self.gh.fail("POST", "/issues/101/labels")
		self.give()
		self.assertEqual(["needs-human"], self.stages(1))
		self.assertIn("move it by hand", self.rig.handed[0][2])
		self.assertEqual([("pr#1", "stuck:navigator")], self.results())

	def recovered(self) -> int:
		return recover.recover_rework(self.ctx, self.rig.tracker, self.rig.forge, "opus", now=datetime.now(timezone.utc) + 2 * HOUR, orca=FakeOrca())

	def test_recovery_leaves_a_pr_that_could_not_be_moved_until_it_is_claimed_again(self):
		"""#369: GitHub refused the move, so the PR is still at `building`; its builder is done all the same."""
		for told, result in (("", "stuck:navigator"), ("Orca is closed", "stuck")):
			with self.subTest(result):
				self.setUp()
				self.pr(1, stage="building")
				self.log("builder-opus", "pr#1", "claimed-rework")
				self.rig.hand_over_fails = told
				self.gh.fail("POST", "/issues/1/labels", 422, times=1)
				self.give()
				self.assertEqual(("pr#1", result), self.results()[-1])
				comments = len(self.gh.comments(1))
				self.assertEqual(0, self.recovered())
				self.assertEqual((["building", "building"], comments), (self.stages(1, 101), len(self.gh.comments(1))))
				self.log("stage", "pr#1", "rework")
				self.log("builder-opus", "pr#1", "claimed-rework")
				self.assertEqual(1, self.recovered())
				self.assertEqual(["rework", "building"], self.stages(1, 101))

	def test_nothing_is_written_without_a_report_or_for_a_pr_that_moved_on(self):
		self.pr(1, stage="building")
		with self.assertRaises(Die):
			self.give(" \n")
		self.stage(1, "qa")
		with self.assertRaises(Die):
			self.give()
		self.assertEqual((["qa"], [], []), (self.stages(1), self.gh.comments(1), self.results()))


if __name__ == "__main__":
	unittest.main()
