"""ship tests an approved PR together with the newest main before it merges it (#243): what it builds, what it pushes, what a
failed, cut or killed gate leaves, and who gets the next turn. The rig (a real origin, a fake GitHub and clock) is test_ship's."""
from __future__ import annotations

import os
import shutil
import subprocess
import time
import unittest
from unittest import mock

import test_ship
from factory import config, context, host
from factory.errors import Die
from factory.ports import MergeResult, Unverified
from line import combination, gate, has_medic, ship, worktree
from test_ship import NAMED, History, ShipCase, passed

MADE: dict[str, str] = {}  # name -> commit


def setUpModule():
	test_ship.setUpModule()
	h = History()
	p = h.commit("p", "the PR", {"p.txt": "p\n"})
	moved = h.commit("moved", "main moved", {"m.txt": "m\n"})
	no_p = h.commit("no_p", "main has a new test", {"checks/no_p": "! [ -e p.txt ]\n"})
	later = h.commit("no_p_later", "main moved with the new test", {"m.txt": "m\n"}, no_p)
	settings = [s for s in (test_ship.RIG.root / config.LIST).read_text(encoding="utf-8").splitlines(True) if not s.startswith("FACTORY_APP=")]
	marks = {"P": p, "MOVED": moved, "NO_P": no_p, "NO_P_LATER": later,
		"FIXED": h.commit("fixed", "main takes the test back", {"checks/no_p": "true\n"}, later),
		"EXTRA": h.commit("extra", "more work", {"p.txt": "p\nmore\n"}, p),
		"Q": h.commit("q", "a PR that needs the first one", {"q.txt": "q\n", "checks/needs_p": "[ -e p.txt ]\n"}),
		"AGAIN": h.commit("again", "main moved again", {"n.txt": "n\n"}, moved),
		"CLASH": h.commit("clash", "main has its own p.txt", {"p.txt": "other\n"}),
		"SETS": h.commit("sets", "a PR that uses a setting", {".factory/config.sh": 'FACTORY_APP="x"\n'}),
		"RETIRED": h.commit("retired", "main retires the setting", {config.LIST: "".join(settings)}),
		"SLOW": h.commit("slow", "main has a slow test", {"checks/slow": "sleep 3\n"})}
	MADE.update({name: sha for sha, name in zip(map(h.write(test_ship.RIG).get, marks.values()), marks)})


def tearDownModule():
	test_ship.tearDownModule()


class NewestMainCase(ShipCase):
	"""PR 7 is P; PR 8, for item 5, is Q. Both were approved with a green gate, on the main the repository starts with."""

	def first(self, **kw) -> int:
		return self.pr(MADE["P"], comments=passed(MADE["P"]), **kw)

	def second(self, sha: str | None = None) -> int:
		sha = sha or MADE["Q"]
		self.gh.add_issue(number=5, labels=["factory:approved"])
		return self.pr(sha, comments=passed(sha), number=8, branch="factory/5-work", body=NAMED.replace("3", "5"))

	def main(self, name: str) -> None:
		self.origin.move("main", MADE[name])

	def parents(self, sha: str) -> list[str]:
		return self.rig.git("rev-list", "--parents", "-n", "1", sha).split()[1:]

	def last_comment(self, n: int = 7) -> str:
		return self.gh.comments(n)[-1]

	def stays_approved(self, n: int = 7) -> None:
		self.assertEqual({"factory:approved"}, self.labels(n))
		self.assertEqual([], self.rig.alerts)

	def folders(self) -> list:
		place = combination.folders_dir(self.rig.ctx)
		return list(place.iterdir()) if place.is_dir() else []


class CombinationTest(NewestMainCase):
	def test_a_PR_that_breaks_a_test_main_got_meanwhile_is_not_merged_and_the_comment_names_the_test(self):
		self.first()
		self.main("NO_P")
		self.assertEqual("PR=7 BLOCKED gate", self.only())
		self.assertFalse(self.merged())
		self.stays_approved()
		self.assertEqual([("pr#7", "blocked:gate-not-green")], self.results())
		self.assertIn("`checks.no_p.test_it`", self.last_comment())
		self.assertEqual(MADE["NO_P"], self.origin.tip("main"))

	def test_a_main_that_moved_is_merged_in_gated_and_exactly_that_commit_lands_with_no_new_review(self):
		self.first()
		self.main("MOVED")
		checkout = lambda: (worktree.branch(self.rig.root), worktree.head(self.rig.root), self.rig.git("status", "--porcelain"),
			self.rig.git("config", "--local", "--list"))
		before = checkout()
		with mock.patch.object(self.rig.forge, "merge", wraps=self.rig.forge.merge) as merge:
			self.assertEqual("PR=7 MERGED", self.only())
		(tested,) = self.gated
		merge.assert_called_once_with("7", tested, "main")
		self.assertEqual([MADE["P"], MADE["MOVED"]], self.parents(tested))
		self.assertEqual([("pr#7", "carried"), ("pr#7", "merged")], self.results())
		self.assertEqual([], self.review_comments())
		self.assertEqual(before, checkout())
		self.assertEqual([], self.folders())

	def test_a_PR_with_the_newest_main_and_a_green_gate_is_not_gated_again(self):
		self.first()
		self.assertEqual("PR=7 MERGED", self.only())
		self.assertEqual([], self.gated)

	def test_the_second_PR_is_tested_with_the_first_already_in_main(self):
		self.first()
		self.second()
		self.assertEqual(["PR=7 MERGED", "PR=8 MERGED"], self.ship())  # Q's own test fails without P
		self.assertEqual(1, len(self.gated))

	def test_a_main_that_moves_during_the_gate_makes_its_result_worthless(self):
		self.first()
		self.main("MOVED")
		self.during = lambda: self.main("AGAIN")
		self.assertEqual("PR=7 MERGED", self.only())
		old, new = self.gated
		self.assertEqual([old, MADE["AGAIN"]], self.parents(new))
		self.assertEqual(new, self.gh.items[7]["head_sha"])

	def test_after_a_conflict_the_branch_is_as_it_was_and_the_next_PR_gets_its_turn(self):
		self.first()
		self.second(test_ship.A)
		self.main("CLASH")
		self.assertEqual(["PR=7 BLOCKED merge (conflict)", "PR=8 MERGED"], self.ship())
		self.assertEqual(MADE["P"], self.origin.tip("factory/3-work"))
		self.stays_approved()
		self.assertIn(("pr#7", "blocked:merge"), self.results())

	def test_after_a_failed_gate_the_next_PR_gets_its_turn(self):
		self.first()
		self.second(test_ship.A)
		self.main("NO_P")
		self.assertEqual(["PR=7 BLOCKED gate", "PR=8 MERGED"], self.ship())

	def test_a_PR_that_leaves_approved_during_the_gate_is_left_alone(self):
		self.first()
		self.main("MOVED")
		self.during = lambda: self.rig.forge.set_stage("7", "rework")
		self.assertRegex(self.only(), "^PR=7 LEFT ")
		self.assertFalse(self.merged())
		self.assertEqual({"factory:rework"}, self.labels())

	def test_a_PR_that_starts_to_close_another_issue_during_the_gate_is_not_merged(self):
		self.first()
		self.main("MOVED")
		self.during = lambda: self.gh.items[7].update(closes=[3, 13])
		self.assertEqual("PR=7 BLOCKED merge would close another issue", self.only())
		self.assertFalse(self.merged())

	def test_what_landed_is_compared_with_what_was_tested(self):
		self.first()
		self.patch(self.origin, "squash", lambda sha: MADE["AGAIN"])  # main moved in the second before the merge
		self.assertEqual("PR=7 MERGED", self.only())
		(line,) = [r for r in self.rig.runs() if r["result"] == "merged"]
		self.assertEqual(f"main now differs from the tested commit {MADE['P'][:12]}", line["note"])


class PushTest(NewestMainCase):
	def before_the_push(self, happens) -> None:
		def scan(repo, base, binary, commit, leaking):
			happens()
			return 0, ["== scan"]
		self.patch(gate, "scan_secrets", scan)
		self.first()
		self.main("MOVED")

	def test_a_branch_that_got_a_commit_or_was_rewound_meanwhile_stays_as_it_is_and_goes_to_review(self):
		for name, sha in (("a commit", MADE["EXTRA"]), ("rewound", self.rig.start)):
			with self.subTest(name):
				self.setUp()
				self.before_the_push(lambda: self.origin.move("factory/3-work", sha))
				self.assertEqual("PR=7 BLOCKED head not approved", self.only())
				self.assertEqual(sha, self.origin.tip("factory/3-work"))
				self.assertEqual([], self.gated)

	def test_a_branch_deleted_meanwhile_is_not_made_again(self):
		def delete():
			self.origin.delete("factory/3-work")
			self.gh.items[7]["state"] = "closed"  # GitHub closes the PR of a deleted branch
		self.before_the_push(delete)
		self.assertRegex(self.only(), "^PR=7 LEFT ")
		self.assertEqual("", self.origin.tip("factory/3-work"))

	def test_a_push_that_fails_for_any_other_reason_is_not_the_PRs_fault(self):
		self.first()
		self.second()
		self.main("MOVED")
		real = host.git
		self.patch(host, "git", lambda repo, *args, **kw: subprocess.CompletedProcess(args, 1, "", "no network")
			if args[0] == "push" and args[-1].endswith("factory/3-work") else real(repo, *args, **kw))
		waiting, second = self.ship(code=1)
		self.assertRegex(waiting, "^PR=7 WAITING not tested: .*no network")
		self.assertEqual("PR=8 BLOCKED gate", second)  # it had its turn; its test needs PR 7
		self.assertEqual({"factory:approved"}, self.labels())
		self.assertRegex(self.printed.splitlines()[-1], "^ship: PR #7 was not tested: ")  # the line the run log keeps of a failed command

	def test_while_GitHub_still_shows_the_old_HEAD_ship_waits_and_builds_nothing_new(self):
		self.before_the_push(lambda: setattr(self.origin, "behind", 8))
		self.assertEqual("PR=7 MERGED", self.only())
		self.assertEqual(1, len(self.gated))
		self.assertGreater(self.naps, 0)

	def test_a_PR_whose_branch_is_not_in_this_repository_is_blocked(self):
		self.first()
		self.main("MOVED")
		self.origin.delete("factory/3-work")
		self.assertEqual("PR=7 BLOCKED merge (conflict?)", self.only())
		self.assertIn("its HEAD is not what origin has as its branch", self.rig.runs()[-1]["note"])
		self.stays_approved()
		self.assertEqual("", self.origin.tip("factory/3-work"))


class KilledTest(NewestMainCase):
	def test_a_run_killed_during_the_gate_is_finished_by_the_next_one(self):
		def killed():
			raise KeyboardInterrupt
		self.first()
		self.main("MOVED")
		self.during = killed
		with self.assertRaises(KeyboardInterrupt):
			self.ship()
		self.assertEqual("pending", self.gh.statuses[self.gated[0]][-1]["state"])
		self.stays_approved()
		self.during = lambda: None
		self.assertEqual("PR=7 MERGED", self.only())
		self.assertEqual(self.gated[0], self.gated[1])  # the pushed merge, not another one on top of it
		self.assertEqual(1, sum("the approval stands" in c for c in self.gh.comments(7)))

	def test_a_run_killed_after_the_gate_leaves_only_the_merge_to_do(self):
		self.first()
		self.main("MOVED")
		with mock.patch.object(self.rig.forge, "required_checks", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
			self.ship()
		self.assertEqual("PR=7 MERGED", self.only())
		self.assertEqual(1, len(self.gated))

	def test_what_a_dead_run_left_is_removed_and_a_folder_still_held_does_not_stop_the_run(self):
		ships = combination.folders_dir(self.rig.ctx)
		half_removed, old = "8-20260101T000000000000", "7-20260101T000000000000"
		(ships / half_removed).mkdir(parents=True)
		self.rig.git("worktree", "add", "-q", "--detach", str(ships / old), "main")
		real = host.remove_tree

		def held(path):
			if path.name == half_removed:
				raise PermissionError("in use")
			real(path)
		self.first()
		with mock.patch.object(host, "remove_tree", held):
			self.assertEqual("PR=7 MERGED", self.only())
		self.assertEqual([half_removed], [f.name for f in self.folders()])
		self.assertNotIn(old, self.rig.git("worktree", "list"))
		self.ship()
		self.assertEqual([], self.folders())


class FaultTest(NewestMainCase):
	"""What is the PR's fault blocks it; what is not leaves it at approved and ends the run with exit 1, which wakes the Medic."""

	def scan(self, code: int, findings=lambda repo: []) -> None:
		def scan(repo, base, binary, commit, leaking):
			if combination.folders_dir(self.rig.ctx) not in repo.parents or not repo.name.startswith("7-"):
				return 0, ["== scan"]
			leaking.update(findings(repo))
			return code, ["== scan", "RuleID:      some-rule"]
		self.patch(gate, "scan_secrets", scan)
		self.first()
		self.second(test_ship.A)
		self.main("MOVED")

	def test_a_secret_that_came_in_with_main(self):
		self.scan(1, lambda repo: [worktree.head(repo)])
		waiting, second = self.ship(code=1)
		self.assertRegex(waiting, "^PR=7 WAITING not tested: the secret scan found something that is already on main")
		self.assertEqual("PR=8 MERGED", second)
		self.stays_approved()
		self.assertEqual(MADE["P"], self.origin.tip("factory/3-work"))

	def test_a_secret_in_the_PRs_own_commit(self):
		self.scan(1, lambda repo: [MADE["P"], worktree.head(repo)])  # and one that came with main
		self.assertEqual(["PR=7 BLOCKED gate", "PR=8 MERGED"], self.ship())
		self.assertIn("the secret scan stopped it", self.last_comment())
		self.assertNotIn("some-rule", self.last_comment())
		self.assertNotIn(MADE["P"][:12], self.last_comment())
		self.assertEqual(MADE["P"], self.origin.tip("factory/3-work"))

	def test_a_scanner_error(self):
		self.scan(2)
		waiting, second = self.ship(code=1)
		self.assertRegex(waiting, "^PR=7 WAITING not tested: the gate ended with fail:scanner")
		self.assertEqual("PR=8 MERGED", second)
		self.stays_approved()

	def test_settings_that_only_the_merge_with_main_breaks(self):
		self.pr(MADE["SETS"], comments=passed(MADE["SETS"]))
		self.second(test_ship.A)
		self.main("RETIRED")
		self.assertEqual(["PR=7 BLOCKED gate", "PR=8 MERGED"], self.ship())
		self.stays_approved()
		self.assertIn("`settings files` (log `gate-", self.last_comment())
		self.assertNotIn("FACTORY_APP", self.last_comment())

	def test_settings_that_git_cannot_read(self):
		self.first()
		self.second(test_ship.A)
		self.main("MOVED")
		with mock.patch.object(config, "check_commit", side_effect=[host.GitError("no memory"), []]):
			waiting, second = self.ship(code=1)
		self.assertEqual("PR=7 WAITING not tested: no memory", waiting)
		self.assertEqual("PR=8 MERGED", second)
		self.stays_approved()
		self.assertEqual("PR=7 MERGED", self.only())

	def test_a_main_that_cannot_be_read_merges_nothing(self):
		self.first()
		self.patch(host, "fetch_base", mock.Mock(side_effect=host.GitError("no network")))
		with self.assertRaisesRegex(Unverified, "could not fetch main from origin: no network"):
			self.ship()
		self.stays_approved()

	def test_a_second_ship_does_nothing(self):
		self.first()
		with host.lock(self.rig.ctx.state_dir / "ship.lock") as held, self.assertRaisesRegex(Die, "another `factory ship` is running"):
			self.assertTrue(held)
			self.ship()
		self.stays_approved()

	def test_in_a_chat_ship_merges_what_is_ready_and_names_the_row_to_change(self):
		self.first()
		self.second()
		self.env = {"ORCA_AGENT_SESSION_ID": "abc"}
		merged, waiting = self.ship(code=1)
		self.assertEqual("PR=7 MERGED", merged)
		self.assertRegex(waiting, "^PR=8 WAITING ")
		self.assertIn("`ship` row of the station table", self.printed)
		self.assertEqual([], self.gated)

	def test_in_a_chat_ship_does_not_wait_for_a_check(self):
		self.first()
		self.gh.protected = ["verify"]
		self.env = {"ORCA_AGENT_SESSION_ID": "abc"}
		self.assertRegex(self.only(code=1), "^PR=7 WAITING ")
		self.assertEqual(0, self.naps)
		self.stays_approved()

	def test_a_chat_that_is_told_when_it_stops_runs_the_gate(self):
		self.first()
		self.main("MOVED")
		self.env["ORCA_AGENT_SESSION_ID"] = "abc"
		self.assertEqual("PR=7 MERGED", self.only())
		self.assertEqual(1, len(self.gated))


class BlockedAgainTest(NewestMainCase):
	"""A PR that is blocked with the newest main waits at approved like any blocked merge (#353), and is tested once."""

	def setUp(self):
		super().setUp()
		(self.rig.ctx.state_dir / "medic-last").unlink(missing_ok=True)

	def conflict(self) -> None:
		self.first()
		self.main("CLASH")

	def failed_gate(self) -> None:
		self.first()
		self.main("NO_P")

	def failed_check(self) -> None:
		self.gh.protected = ["verify"]
		self.first()
		self.gh.add_check_run(MADE["P"], "verify", "FAILURE")

	def secret(self) -> None:
		def scan(repo, base, binary, commit, leaking):
			self.scanned.append(commit)
			leaking.add(MADE["P"])
			return 1, ["== scan"]
		self.scanned: list[str] = []
		self.patch(gate, "scan_secrets", scan)
		self.first()
		self.main("MOVED")

	def test_a_second_run_with_nothing_changed_tests_and_comments_nothing_and_the_sixth_block_goes_to_the_navigator(self):
		for block, result, comments in ((self.conflict, "blocked:merge", 0), (self.failed_gate, "blocked:gate-not-green", 1),
				(self.failed_check, "blocked:check-failed", 1), (self.secret, "blocked:gate-not-green", 1)):
			with self.subTest(block.__name__):
				self.setUp()
				block()
				before = len(self.gh.comments(7))
				self.ship()
				self.stays_approved()
				self.assertEqual(0, has_medic.run(self.rig.ctx, []))
				self.assertEqual(before + comments, len(self.gh.comments(7)))
				gated, head = list(self.gated), self.origin.tip("factory/3-work")
				for _ in range(4):
					self.ship()
				self.stays_approved()
				self.assertEqual((gated, head), (self.gated, self.origin.tip("factory/3-work")))
				self.assertEqual(before + comments, len(self.gh.comments(7)))
				self.assertEqual([result] * 5, [r for _, r in self.results()])
				self.ship()
				self.assertEqual({"factory:needs-human"}, self.labels())
				self.assertEqual((1, []), (len(self.rig.handed), self.rig.alerts))
				if block == self.secret:
					self.assertEqual(1, len(self.scanned))

	def test_a_failed_combination_is_tested_and_commented_on_again_once_main_has_moved(self):
		self.failed_gate()
		self.ship()
		before = len(self.gh.comments(7))
		self.main("NO_P_LATER")
		self.assertEqual("PR=7 BLOCKED gate", self.only())
		self.assertEqual((2, before + 1), (len(self.gated), len(self.gh.comments(7))))
		self.main("FIXED")
		self.assertEqual("PR=7 MERGED", self.only())


class FolderTest(NewestMainCase):
	def test_the_gate_runs_outside_the_git_folder_because_jest_finds_no_tests_there(self):
		self.first()
		self.main("MOVED")
		ran_in = []
		run = gate.run_on
		self.patch(gate, "run_on", lambda ctx, forge, repo, *args, **kw: ran_in.append(repo) or run(ctx, forge, repo, *args, **kw))
		self.assertEqual("PR=7 MERGED", self.only())
		(folder,) = ran_in
		self.assertEqual(self.rig.root.with_name(self.rig.root.name + "-wt") / "factory-ship", folder.parent)
		self.assertNotIn(".git", folder.parts)
		self.assertRegex(folder.name, combination.OWN_FOLDER)

	def test_from_a_worktree_of_the_repository_the_place_is_the_same(self):
		linked = self.rig.repo.tmp / "linked"
		self.rig.git("worktree", "add", "-q", "--detach", str(linked), "main")
		self.addCleanup(self.rig.git, "worktree", "remove", "--force", str(linked))
		(linked / "factory").mkdir(exist_ok=True)
		self.assertEqual(combination.folders_dir(self.rig.ctx), combination.folders_dir(context.place(linked / "factory")))

	def test_the_sweep_leaves_every_folder_alone_that_ship_did_not_make(self):
		ships = combination.folders_dir(self.rig.ctx)
		others = [ships.parent / ".targets" / "builder", ships.parent / "bot-builder-opus-20260101T000000", ships / "7-my-work", ships / "notes"]
		for other in others:
			other.mkdir(parents=True)
			self.addCleanup(shutil.rmtree, other)
		(ships / "7-20260101T000000000000").mkdir()
		self.first()
		self.assertEqual("PR=7 MERGED", self.only())
		self.assertEqual(["7-my-work", "notes"], sorted(f.name for f in self.folders()))
		self.assertTrue(all(other.is_dir() for other in others))

	def test_a_folder_that_cannot_be_made_is_not_the_PRs_fault(self):
		self.first()
		self.second()  # needs a gate once PR 7 is in main
		ships = combination.folders_dir(self.rig.ctx)
		shutil.rmtree(ships, ignore_errors=True)
		ships.parent.mkdir(exist_ok=True)
		ships.write_text("in the way")
		self.addCleanup(ships.unlink)
		merged, waiting = self.ship(code=1)
		self.assertEqual("PR=7 MERGED", merged)
		self.assertRegex(waiting, "^PR=8 WAITING not tested: could not make ")
		self.stays_approved(8)


class RequiredCheckTest(NewestMainCase):
	def setUp(self):
		super().setUp()
		self.gh.protected = ["verify"]

	def test_no_merge_is_tried_until_the_check_has_reported_and_passed(self):
		self.first()
		naps = []

		def report(real=self.sleep):
			naps.append(self.gh.called("PUT", "merge"))
			if len(naps) == 2:
				self.gh.add_check_run(MADE["P"], "verify", None)
			if len(naps) == 3:
				self.gh.check_runs.clear()
				self.gh.add_check_run(MADE["P"], "verify")
		self.sleep = lambda seconds, real=self.sleep: (real(seconds), report())
		self.assertEqual("PR=7 MERGED", self.only())
		self.assertEqual([[], [], []], naps)

	def test_a_check_that_failed_blocks_the_PR_and_the_comment_names_it(self):
		self.first()
		self.gh.add_check_run(MADE["P"], "verify", "FAILURE")
		self.assertEqual("PR=7 BLOCKED required check failed", self.only())
		self.assertIn("`verify`", self.last_comment())
		self.assertEqual([("pr#7", "blocked:check-failed")], self.results())
		self.stays_approved()

	def test_a_check_that_hangs_for_a_whole_run_blocks_the_PR(self):
		self.first()
		self.assertEqual("PR=7 BLOCKED check stuck", self.only())
		self.assertEqual([("pr#7", "blocked:check-stuck")], self.results())
		self.assertIn("FACTORY_LEASE_TTL", self.rig.alerts[0][1])

	def test_a_check_that_hangs_from_the_gates_push_to_the_end_of_the_run_blocks_the_PR(self):
		"""Were it left for the next run, a main that moved by then would start it all over, with nobody told."""
		self.first()
		self.main("MOVED")
		self.assertEqual("PR=7 BLOCKED check stuck", self.only())

	def test_a_check_still_running_when_time_is_up_leaves_a_PR_that_shared_the_run_for_the_next_one(self):
		self.first()
		self.gh.add_check_run(MADE["P"], "verify")
		self.gh.statuses.pop(MADE["P"])  # so that PR 7 has a gate of its own first
		self.second()
		blocked, waiting = self.ship()
		self.assertEqual("PR=7 MERGED", blocked)
		self.assertRegex(waiting, "^PR=8 WAITING waited for the required check `verify`")
		self.stays_approved(8)
		self.gh.add_check_run(self.gated[1], "verify")
		self.assertEqual("PR=8 MERGED", self.only())
		self.assertEqual(2, len(self.gated))

	def test_a_merge_the_forge_refuses_at_first_is_tried_again(self):
		self.gh.protected = []
		self.first()
		self.main("MOVED")
		real = self.rig.forge.merge
		with mock.patch.object(self.rig.forge, "merge", side_effect=[MergeResult.REFUSED, MergeResult.HEAD_MOVED]) as merge:
			self.sleep = lambda seconds, nap=self.sleep: (nap(seconds), merge.call_count == 2 and setattr(merge, "side_effect", real))
			self.assertEqual("PR=7 MERGED", self.only())
		self.assertEqual([("pr#7", "carried"), ("pr#7", "merged")], self.results())  # carried is said once, not at every try

	def test_one_refusal_at_the_end_of_a_long_wait_does_not_block_the_PR(self):
		self.first()
		self.patch(self.rig.forge, "merge", lambda id, sha, base: MergeResult.REFUSED)

		def nap(seconds, real=self.sleep):
			real(seconds)
			if self.clock > 1_000_000 + 3600 - 120 - 300:
				self.gh.add_check_run(MADE["P"], "verify")
		self.sleep = nap
		self.assertRegex(self.only(), "^PR=7 WAITING could not be merged")
		self.stays_approved()


class TimeTest(NewestMainCase):
	def gate_takes(self, minutes: float) -> None:
		self.during = lambda: setattr(self, "clock", self.clock + minutes * 60)

	def stopped(self) -> None:
		self.patch(gate, "_run_script", lambda script, repo, out, stop: self.gated.append(worktree.head(repo)))

	def test_a_gate_that_had_the_whole_run_and_did_not_finish_blocks_the_PR(self):
		"""The real verify.sh, really stopped."""
		self.first()
		self.main("SLOW")
		self.env["FACTORY_STOP_AT"] = str(int(self.clock) + ship.MARGIN + 1)
		began = time.monotonic()
		self.assertEqual("PR=7 BLOCKED gate timeout", self.only())
		self.assertEqual([("pr#7", "blocked:gate-timeout")], self.results())
		self.assertEqual("pending", self.gh.statuses[self.gated[0]][-1]["state"])
		self.assertIn("FACTORY_LEASE_TTL", self.rig.alerts[0][1])
		self.assertLess(time.monotonic() - began, 30)
		while self.folders():  # on Windows what verify.sh started may live on for its 3 seconds and hold the folder
			self.assertLess(time.monotonic() - began, 60)
			time.sleep(0.2)
			combination.sweep(self.rig.ctx)

	def test_ship_stops_two_minutes_before_it_would_be_stopped(self):
		self.gh.protected = ["verify"]
		self.first()
		self.env["FACTORY_STOP_AT"] = str(int(self.clock) + 120 + 10)
		self.assertEqual("PR=7 BLOCKED check stuck", self.only())
		self.assertEqual(0, self.naps)

	def test_a_second_gate_of_the_same_PR_starts_only_when_it_still_fits(self):
		self.first()
		self.main("MOVED")
		self.during = lambda: (setattr(self, "clock", self.clock + 35 * 60), self.main("AGAIN"))
		self.assertEqual("PR=7 WAITING too little time left in this run for its gate", self.only())
		self.assertEqual(1, len(self.gated))

	def test_a_gate_cut_after_another_PRs_gate_leaves_the_PR_for_the_next_run(self):
		self.first()
		self.second()
		self.main("MOVED")
		self.during = self.stopped
		merged, waiting = self.ship()
		self.assertEqual("PR=7 MERGED", merged)
		self.assertRegex(waiting, "^PR=8 WAITING this run's time was up")
		self.stays_approved(8)
		self.assertIn(("pr#8", "waiting"), self.results())

	def test_no_gate_starts_when_the_wait_of_an_earlier_PR_used_up_the_time(self):
		self.gh.protected = ["verify"]
		self.first()
		self.second()
		self.gh.statuses.pop(MADE["Q"])  # PR 8 needs a gate, PR 7 only its check
		self.assertEqual(["PR=7 BLOCKED check stuck", "PR=8 WAITING too little time left in this run for its gate"], self.ship())
		self.assertEqual([], self.gated)

	def test_another_gate_starts_only_when_the_longest_one_still_fits(self):
		for minutes, count in ((25, 2), (35, 1)):
			with self.subTest(minutes=minutes):
				self.setUp()
				self.first()
				self.second()
				self.main("MOVED")
				self.gate_takes(minutes)
				self.assertEqual("PR=7 MERGED", self.ship()[0])
				self.assertEqual(count, len(self.gated))

	def test_the_stop_time_is_taken_out_of_the_environment(self):
		ship.run(self.rig.ctx, self.rig.tracker, self.rig.forge, [], self.env, lambda: self.clock, self.sleep)
		self.assertEqual({}, self.env)


class FailedNamesTest(NewestMainCase):
	def comment_for(self, output: str, later: str = "") -> str:
		"""What ship writes about a PR whose failed gate printed this. `later`: the kept log of another gate on the commit."""
		self.setUp()
		for old in self.rig.ctx.logs.glob("gate-*"):
			old.unlink()
		self.first(gate=False)
		self.gh.add_status(MADE["P"], "failure")
		log = self.rig.ctx.logs / f"gate-{MADE['P'][:12]}-fail-20260101T000000Z.log"
		log.write_text(f"{gate.VERIFY_LINE}origin/main at {MADE['P']}\n{output}\n", encoding="utf-8")
		os.utime(log, (1_700_000_000, 1_700_000_000))
		if later:
			log.with_name(f"gate-{MADE['P'][:12]}-2-fail-20260101T000100Z.log").write_text(later, encoding="utf-8")
		self.assertEqual("PR=7 BLOCKED gate", self.only())
		return self.last_comment()

	def test_the_comment_holds_only_names_in_a_fixed_form(self):
		token = "ghp_" + "x" * 36
		got = self.comment_for("\n".join(["ok   shellcheck", "FAIL dev/python tests", f"     FAIL: test_a (test_x.C.test_a) (key='{token}')",
			"     ERROR: setUpClass (test_y.D)", "     FAIL: test_a (test_x.C.test_a)", f"FAIL: test_b ({token})", f"FAIL {token}",
			f"FAIL changelog file: {token}", f"AssertionError: {token}", "FAIL " + "long " * 20]))
		self.assertIn("`dev/python tests`, `test_x.C.test_a`, `test_y.D` (log `gate-", got)
		self.assertNotIn("ghp_", got)
		self.assertNotIn("long", got)
		self.assertNotIn(self.rig.ctx.logs.as_posix(), got)

	def test_at_most_ten_names_then_how_many_more(self):
		got = self.comment_for("\n".join(f"FAIL: test_{n} (t.C.test_{n})" for n in range(13)))
		self.assertIn("`t.C.test_9` and 3 more", got)
		self.assertNotIn("test_10", got)

	def test_a_later_gate_that_never_ran_the_tests_does_not_hide_the_names(self):
		self.assertIn("`t.C.test_1`", self.comment_for("FAIL: test_1 (t.C.test_1)", later="== secret scan (before push)\nscanner error\n"))

	def test_an_output_in_another_form_is_said_to_be_so_with_the_log(self):
		got = self.comment_for("not ok 1 - it works")
		self.assertIn("names no test in a form ship knows", got)
		self.assertIn("-fail-20260101T000000Z.log`", got)
		self.assertNotIn("it works", got)


if __name__ == "__main__":
	unittest.main()
