"""claim and has-work (the builder takes work, WIP under a lock, dependencies) over the GitHub fake.
Ported from the old claim-test.sh; each test names its check. The parallel checks run the claims as threads in one
process, each holding a real file lock, against one fake whose list reads are slow enough for the runs to overlap."""
from __future__ import annotations

import contextlib
import dataclasses
import io
import os
import threading
import unittest
from unittest import mock

from factory import host
from factory.config import Config
from factory.errors import Die, Usage
from fakegithub import Rig, cut_off, no_user, not_json
from line import claim, has_work


def blocked(on: int) -> str:
	return f"**Depends on: #{on} (merge first).**"


class ClaimCase(unittest.TestCase):
	@classmethod
	def setUpClass(cls):
		cls.rig = Rig()

	@classmethod
	def tearDownClass(cls):
		cls.rig.close()

	def setUp(self):
		self.rig.reset()
		self.gh = self.rig.gh

	def ready(self, n: int, lane: str = "sonnet", body: str = "") -> None:
		self.gh.add_issue(number=n, labels=["factory:ready", f"builder:{lane}"], body=body)

	def running(self, n: int, lane: str = "sonnet") -> None:
		self.gh.add_issue(number=n, labels=["factory:building", f"builder:{lane}"])

	def labels(self, n: int) -> str:
		return ",".join(sorted(self.gh.labels(n)))

	def building(self) -> int:
		return sum("factory:building" in it["labels"] for it in self.gh.items.values())

	def claim_cmd(self, lane: str = "sonnet"):
		"""(exit code, stdout) of `factory claim`; a Die is the exit 1 with its message on stderr"""
		out = io.StringIO()
		with contextlib.redirect_stdout(out):
			rc = claim.run(self.rig.ctx, self.rig.tracker, self.rig.forge, [lane])
		return rc, out.getvalue()

	def has_work(self, lane: str = "sonnet"):
		out, err = io.StringIO(), io.StringIO()
		with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
			rc = has_work.run(self.rig.ctx, self.rig.tracker, self.rig.forge, [lane])
		return rc, err.getvalue(), out.getvalue()

	def issue_printed(self, out: str) -> str:
		return next((x.split("=", 1)[1] for x in out.splitlines() if x.startswith("ISSUE=")), "")

	def results(self, result: str) -> list[dict]:
		return [r for r in self.rig.runs() if r["result"] == result]


class ClaimTest(ClaimCase):
	def test_K1_exit_0(self):
		"""K1 exit 0"""
		self.ready(5)
		self.ready(3)
		self.assertEqual(0, self.claim_cmd()[0])

	def test_K1_takes_the_lowest_issue(self):
		"""K1 takes the lowest issue"""
		self.ready(5)
		self.ready(3)
		self.assertEqual("3", self.issue_printed(self.claim_cmd()[1]))

	def test_K1_moves_to_building(self):
		"""K1 moves to building"""
		self.ready(5)
		self.ready(3)
		self.claim_cmd()
		self.assertEqual("builder:sonnet,factory:building", self.labels(3))

	def test_K1_releases_the_lock_on_exit(self):
		"""K1 releases the lock on exit"""
		self.ready(3)
		self.claim_cmd()
		with host.lock(self.rig.lock_path("sonnet"), 0) as held:
			self.assertTrue(held)

	def test_the_claim_prints_the_four_lines_and_names_the_branch(self):
		self.gh.add_issue(number=3, title="Fix the login: tìm lại mật khẩu!", labels=["factory:ready", "builder:sonnet"])
		rc, out = self.claim_cmd()
		self.assertEqual(["MODE=new", "ISSUE=3", "PR=", "BRANCH=factory/3-fix-the-login-t-m-l-i-m-t-kh-u"], out.splitlines())
		self.assertTrue(self.gh.comments(3)[0].startswith("🔨 Builder·sonnet claimed this at "))
		self.assertEqual(["acme"], self.gh.items[3]["assignees"])
		(line,) = self.results("claimed")
		self.assertEqual(("builder-sonnet", "issue#3"), (line["station"], line["ref"]))

	def test_the_branch_slug_of_a_title_with_nothing_to_keep_is_the_issue(self):
		self.assertEqual("issue-4", claim.slug("!!!", "4"))
		self.assertEqual("a" * 40, claim.slug("a" * 60, "4"))
		self.assertEqual("x-y", claim.slug("--x  y--", "4"))

	def test_work_sent_back_comes_first(self):
		self.ready(3)
		self.gh.add_pr(number=8, labels=["factory:rework", "builder:sonnet"], branch="factory/2-old", body="Closes #2")
		rc, out = self.claim_cmd()
		self.assertEqual(["MODE=rework", "PR=8", "ISSUE=2", "BRANCH=factory/2-old"], out.splitlines())
		self.assertEqual({"factory:building", "builder:sonnet"}, self.gh.labels(8))
		self.assertEqual("factory:ready", sorted(self.gh.labels(3))[1])  # the new issue waits
		self.assertEqual(["pr#8"], [r["ref"] for r in self.results("claimed-rework")])

	def test_the_rework_of_a_high_priority_issue_comes_first(self):
		self.gh.add_issue(number=2)
		self.gh.add_issue(number=3, labels=["priority:high"])
		self.gh.add_pr(number=8, labels=["factory:rework", "builder:sonnet"], branch="factory/2-old")
		self.gh.add_pr(number=9, labels=["factory:rework", "builder:sonnet"], branch="factory/3-new")
		self.assertEqual(["MODE=rework", "PR=9", "ISSUE=3", "BRANCH=factory/3-new"], self.claim_cmd()[1].splitlines())

	def test_sent_back_work_is_claimed_oldest_first_when_the_issues_cannot_be_understood(self):
		for how in (not_json, no_user, cut_off):
			with self.subTest(how=how.__name__):
				self.rig.reset()
				self.gh = self.rig.gh
				self.gh.add_issue(number=2)
				self.gh.add_issue(number=3, labels=["priority:high"])
				self.gh.add_pr(number=8, labels=["factory:rework", "builder:sonnet"], branch="factory/2-old")
				self.gh.add_pr(number=9, labels=["factory:rework", "builder:sonnet"], branch="factory/3-new")
				self.gh.spoil("GET", "issues", how)
				self.assertEqual(["MODE=rework", "PR=8", "ISSUE=2", "BRANCH=factory/2-old"], self.claim_cmd()[1].splitlines())
				self.assertEqual([("builder-sonnet", "priority-error"), ("builder-sonnet", "claimed-rework")],
					[(r["station"], r["result"]) for r in self.rig.runs()])

	def test_a_rework_whose_body_has_no_mark_takes_its_item_from_the_branch(self):
		"""#89: ship sends such a PR to rework so open-pr writes the description again; the builder needs the item for that."""
		self.gh.add_pr(number=8, labels=["factory:rework", "builder:sonnet"], branch="factory/2-old", body="hand-edited, no mark")
		self.assertEqual(["MODE=rework", "PR=8", "ISSUE=2", "BRANCH=factory/2-old"], self.claim_cmd()[1].splitlines())

	def test_a_rework_whose_body_names_another_item_takes_its_item_from_the_branch(self):
		"""#89: the branch wins over a closing line left in a hand-edited body."""
		self.gh.add_pr(number=8, labels=["factory:rework", "builder:sonnet"], branch="factory/2-old", body="hand-edited, no mark; fixes #13")
		self.assertEqual(["MODE=rework", "PR=8", "ISSUE=2", "BRANCH=factory/2-old"], self.claim_cmd()[1].splitlines())

	def test_rework_of_the_other_lane_is_not_taken(self):
		self.gh.add_pr(number=8, labels=["factory:rework", "builder:opus"])
		with self.assertRaises(Die):
			self.claim_cmd()

	def test_rework_is_claimed_even_when_the_lane_is_full(self):
		self.running(1)
		self.gh.add_pr(number=8, labels=["factory:rework", "builder:sonnet"])
		self.assertEqual("rework", self.claim_cmd()[1].splitlines()[0].split("=")[1])

	def test_a_stranger_issue_is_never_claimed(self):
		self.gh.add_issue(number=3, labels=["factory:ready", "builder:sonnet"], author="stranger")
		with self.assertRaises(Die):
			self.claim_cmd()
		self.assertEqual("builder:sonnet,factory:ready", self.labels(3))

	def test_K2_non_zero_exit(self):
		"""K2 non-zero exit"""
		self.running(1)
		self.ready(5)
		with self.assertRaises(Die) as e:  # cli.main prints it and exits 1
			self.claim_cmd()
		self.assertIn("WIP full (1/1) for lane sonnet", str(e.exception))

	def test_K2_ready_issue_keeps_its_labels(self):
		"""K2 ready issue keeps its labels"""
		self.running(1)
		self.ready(5)
		with self.assertRaises(Die):
			self.claim_cmd()
		self.assertEqual("builder:sonnet,factory:ready", self.labels(5))

	def test_K2_logs_wip_full(self):
		"""K2 ghi wip-full"""
		self.running(1)
		self.ready(5)
		with self.assertRaises(Die):
			self.claim_cmd()
		(line,) = self.results("wip-full")
		self.assertEqual("building=1", line["note"])

	def test_K2_building_in_another_lane_does_not_count(self):
		"""K2 building in another lane does not count"""
		self.running(1, "opus")
		self.ready(5)
		self.assertEqual(0, self.claim_cmd()[0])

	def queued(self, n: int) -> None:
		for i in range(n):
			self.gh.add_pr(labels=["factory:review", "builder:opus"])

	def test_review_full_takes_nothing_and_logs(self):
		"""a full review queue: claim takes nothing, has-work says no"""
		self.queued(4)
		self.ready(5)
		with self.assertRaises(Die):
			self.claim_cmd()
		self.assertEqual("builder:sonnet,factory:ready", self.labels(5))
		(line,) = self.results("review-full")
		self.assertEqual("review=4", line["note"])
		self.assertEqual(1, self.has_work()[0])

	def test_review_full_still_claims_rework(self):
		self.queued(4)
		self.gh.add_pr(number=20, labels=["factory:rework", "builder:sonnet"], branch="factory/2-old", body="Closes #2")
		self.assertEqual(0, self.has_work()[0])
		self.assertEqual("rework", self.claim_cmd()[1].splitlines()[0].split("=")[1])

	def test_review_below_the_limit_claims(self):
		self.queued(3)
		self.ready(5)
		self.assertEqual(0, self.has_work()[0])
		self.assertEqual("5", self.issue_printed(self.claim_cmd()[1]))

	def test_review_queue_max_zero_turns_it_off(self):
		self.queued(5)
		self.ready(6)
		off = dataclasses.replace(self.rig.ctx, cfg=Config({"FACTORY_REVIEW_QUEUE_MAX": "0"}, {}))
		self.assertEqual("6", claim.claim(off, self.rig.tracker, self.rig.forge, "sonnet").issue)

	def test_review_queue_max_defaults_to_four(self):
		"""an install whose config.sh predates the setting"""
		self.queued(4)
		self.ready(5)
		unset = dataclasses.replace(self.rig.ctx, cfg=Config({}, {}))
		self.assertEqual(1, has_work.run(unset, self.rig.tracker, self.rig.forge, ["sonnet"]))
		with self.assertRaises(Die):
			claim.claim(unset, self.rig.tracker, self.rig.forge, "sonnet")
		self.assertEqual("builder:sonnet,factory:ready", self.labels(5))

	def test_a_wip_limit_of_two_lets_a_second_run_in(self):
		two = dataclasses.replace(self.rig.ctx, cfg=Config({"FACTORY_WIP_SONNET": "2"}, {}))
		self.running(1)
		self.ready(5)
		self.assertEqual("5", claim.claim(two, self.rig.tracker, self.rig.forge, "sonnet").issue)

	def test_a_bad_lane_is_a_usage_error(self):
		for lane in ("", "Opus", "a b"):
			with self.assertRaises(Usage):
				claim.run(self.rig.ctx, self.rig.tracker, self.rig.forge, [lane])


class PriorityClaimTest(ClaimCase):
	"""The owner reorders the queue with a label: high first, then normal (no label), then low, oldest first within each."""

	def ready_with(self, n: int, *labels: str) -> None:
		self.gh.add_issue(number=n, labels=["factory:ready", "builder:sonnet", *labels])

	def taken(self) -> list[str]:
		"""the issues successive claims take, until the lane has none (each claim is finished before the next)"""
		got = []
		while True:
			try:
				got.append(self.issue_printed(self.claim_cmd()[1]))
			except Die:
				return got
			self.gh.items[int(got[-1])]["labels"] = ["factory:review"]

	def test_a_newer_high_priority_issue_is_taken_before_an_older_normal_one(self):
		self.ready_with(3)
		self.ready_with(5, "priority:high")
		self.assertEqual("5", self.issue_printed(self.claim_cmd()[1]))

	def test_low_comes_after_normal_and_each_is_oldest_first(self):
		self.ready_with(1, "priority:low")
		self.ready_with(2)
		self.ready_with(3, "priority:high")
		self.ready_with(4, "priority:low")
		self.ready_with(5)
		self.ready_with(6, "priority:high")
		self.assertEqual(["3", "6", "2", "5", "1", "4"], self.taken())

	def test_an_issue_with_no_priority_label_is_normal(self):
		self.ready_with(3, "size:S")
		self.ready_with(4, "priority:low")
		self.ready_with(5, "ui")
		self.assertEqual(["3", "5", "4"], self.taken())

	def test_both_labels_count_as_high(self):
		self.ready_with(3)
		self.ready_with(4, "priority:low", "priority:high")
		self.assertEqual("4", self.issue_printed(self.claim_cmd()[1]))

	def test_a_high_priority_issue_that_waits_for_a_dependency_does_not_hold_the_queue(self):
		self.gh.add_issue(number=2, labels=["factory:building", "builder:opus"])
		self.ready_with(5, "priority:high")
		self.gh.items[5]["body"] = blocked(2)
		self.ready_with(6)
		self.assertEqual("6", self.issue_printed(self.claim_cmd()[1]))

	def test_work_sent_back_still_comes_before_a_high_priority_issue(self):
		self.ready_with(5, "priority:high")
		self.gh.add_pr(number=8, labels=["factory:rework", "builder:sonnet"], branch="factory/2-old", body="Closes #2")
		self.assertEqual("rework", self.claim_cmd()[1].splitlines()[0].split("=")[1])

	def test_priority_does_not_let_a_stranger_issue_in(self):
		self.gh.add_issue(number=3, labels=["factory:ready", "builder:sonnet", "priority:high"], author="stranger")
		self.ready_with(4)
		self.assertEqual("4", self.issue_printed(self.claim_cmd()[1]))


class ParallelClaimTest(ClaimCase):
	"""Two runs of the same lane at once must not both see 'room left'."""

	def setUp(self):
		super().setUp()
		self.rig.reset(latency=0.05)
		self.gh = self.rig.gh

	def race(self, runs: int) -> int:
		"""Start `runs` claims at once; how many took work."""
		results, errors = [], []
		start = threading.Barrier(runs)

		def one():
			start.wait()
			try:
				claim.claim(self.rig.ctx, self.rig.tracker, self.rig.forge, "sonnet")
				results.append(True)
			except Die:
				results.append(False)
			except Exception as e:
				errors.append(e)
		threads = [threading.Thread(target=one) for _ in range(runs)]
		for t in threads:
			t.start()
		for t in threads:
			t.join(60)
		self.assertEqual([], errors)
		return sum(results)

	def test_K3_exactly_one_run_succeeds(self):
		"""K3 exactly one run succeeds"""
		self.ready(5)
		self.ready(6)
		self.assertEqual(1, self.race(2))

	def test_K3_only_one_issue_building(self):
		"""K3 only one issue building"""
		self.ready(5)
		self.ready(6)
		self.race(2)
		self.assertEqual(1, self.building())

	def old_lock(self) -> None:
		"""A lock file left by a dead run, nobody holding it."""
		p = self.rig.lock_path("sonnet")
		p.write_bytes(b"")
		os.utime(p, (1577836800, 1577836800))

	def test_K4_takes_work_despite_the_old_lock(self):
		"""K4 takes work despite the old lock"""
		self.ready(5)
		self.old_lock()
		self.assertEqual(0, self.claim_cmd()[0])

	def test_K4_takes_issue_5(self):
		"""K4 takes issue 5"""
		self.ready(5)
		self.old_lock()
		self.assertEqual("5", self.issue_printed(self.claim_cmd()[1]))

	def test_K5_old_lock_and_8_runs_rounds_with_not_1_taker(self):
		"""K5 old lock + 8 runs: rounds with ≠1 taker"""
		bad = 0
		for _ in range(10):
			self.rig.reset(latency=0.02)
			self.gh = self.rig.gh
			self.ready(5)
			self.ready(6)
			self.old_lock()
			if self.race(8) != 1 or self.building() != 1:
				bad += 1
		self.assertEqual(0, bad)

	def test_a_claim_that_cannot_get_the_lock_stops_instead_of_going_on(self):
		self.ready(5)
		real = host.lock
		with host.lock(self.rig.lock_path("sonnet"), 0), mock.patch.object(host, "lock", lambda path, wait=0: real(path, 0.1)):  # the real wait is 30 s
			with self.assertRaises(Die) as e:
				claim.claim(self.rig.ctx, self.rig.tracker, self.rig.forge, "sonnet")
		self.assertIn("still holds the lock", str(e.exception))
		self.assertEqual("builder:sonnet,factory:ready", self.labels(5))


class DependencyClaimTest(ClaimCase):
	def test_K6_precheck_opens_no_run(self):
		"""K6 precheck opens no run"""
		self.ready(5, body=blocked(11))
		self.gh.fail("GET", "issues/11", 503)
		self.assertEqual(1, self.has_work()[0])

	def test_K6_precheck_reports_the_lookup_error(self):
		"""K6 precheck reports the lookup error"""
		self.ready(5, body=blocked(11))
		self.gh.fail("GET", "issues/11", 503)
		self.assertIn("could not read the state of #11", self.has_work()[1])

	def test_K6_claim_non_zero_exit(self):
		"""K6 claim non-zero exit"""
		self.ready(5, body=blocked(11))
		self.gh.fail("GET", "issues/11", 503)
		with self.assertRaises(Die):
			self.claim_cmd()

	def test_K6_claim_prints_no_ISSUE(self):
		"""K6 claim prints no ISSUE"""
		self.ready(5, body=blocked(11))
		self.gh.fail("GET", "issues/11", 503)
		out = io.StringIO()
		with contextlib.redirect_stdout(out), self.assertRaises(Die):
			claim.run(self.rig.ctx, self.rig.tracker, self.rig.forge, ["sonnet"])
		self.assertEqual("", self.issue_printed(out.getvalue()))

	def test_K6_claim_reports_unverified(self):
		"""K6 claim reports unverified"""
		self.ready(5, body=blocked(11))
		self.gh.fail("GET", "issues/11", 503)
		with self.assertRaises(Die) as e:
			self.claim_cmd()
		self.assertIn("could not verify the dependencies of #5", str(e.exception))

	def test_K6_issue_stays_ready(self):
		"""K6 issue stays ready"""
		self.ready(5, body=blocked(11))
		self.gh.fail("GET", "issues/11", 503)
		with self.assertRaises(Die):
			self.claim_cmd()
		self.assertEqual("builder:sonnet,factory:ready", self.labels(5))

	def test_K6_logs_deps_error(self):
		"""K6 ghi deps-error"""
		self.ready(5, body=blocked(11))
		self.gh.fail("GET", "issues/11", 503)
		with self.assertRaises(Die):
			self.claim_cmd()
		self.assertEqual(1, len(self.results("deps-error")))

	def test_K6b_skips_5_takes_6(self):
		"""K6b skips #5, takes #6"""
		self.ready(5, body=blocked(11))
		self.ready(6)
		self.gh.fail("GET", "issues/11", 503)
		self.assertEqual("6", self.issue_printed(self.claim_cmd()[1]))

	def test_a_dependency_still_open_is_skipped_and_logged(self):
		self.gh.add_issue(number=11)
		self.ready(5, body=blocked(11))
		self.ready(6)
		self.assertEqual(0, self.has_work()[0])
		self.assertEqual("6", self.issue_printed(self.claim_cmd()[1]))
		(line,) = self.results("skipped-deps")
		self.assertEqual(("issue#5", "waiting for #11"), (line["ref"], line["note"]))

	def test_has_work_with_only_blocked_issues_is_no_work(self):
		self.gh.add_issue(number=11)
		self.ready(5, body=blocked(11))
		self.assertEqual(1, self.has_work()[0])

	def test_has_work_for_a_full_lane_is_no_work(self):
		self.running(1)
		self.ready(5)
		self.assertEqual(1, self.has_work()[0])

	def test_has_work_for_work_sent_back_even_when_full(self):
		self.running(1)
		self.gh.add_pr(number=8, labels=["factory:rework", "builder:sonnet"])
		self.assertEqual(0, self.has_work()[0])

	def test_has_work_for_a_ready_issue(self):
		self.ready(5)
		self.assertEqual(0, self.has_work()[0])
		self.assertEqual(1, self.has_work("opus")[0])

	def reports(self, lane: str = "sonnet") -> str:
		"""what has-work prints, the word the scheduler picks the run's effort by (#155)"""
		rc, _, out = self.has_work(lane)
		self.assertEqual(0, rc)
		return out

	def test_has_work_reports_rework_first_even_with_ready_issues(self):
		self.gh.add_issue(number=5, labels=["factory:ready", "builder:sonnet", "size:S"])
		self.gh.add_pr(number=8, labels=["factory:rework", "builder:sonnet"])
		self.assertEqual("rework\n", self.reports())

	def test_has_work_reports_new_for_a_ready_issue_of_either_size(self):
		self.gh.add_issue(number=5, labels=["factory:ready", "builder:sonnet", "size:S"])
		self.gh.add_issue(number=6, labels=["factory:ready", "builder:opus", "size:M"])
		self.assertEqual("new\n", self.reports())
		self.assertEqual("new\n", self.reports("opus"))


if __name__ == "__main__":
	unittest.main()
