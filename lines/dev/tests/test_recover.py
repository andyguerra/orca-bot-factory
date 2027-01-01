"""#56: a claimed issue whose builder is gone goes back to ready, or gets its PR when the dead run's branch passed the gate,
over the GitHub fake, a real checkout with an origin and the fake Orca."""
from __future__ import annotations

import contextlib
import dataclasses
import io
import json
import os
import shutil
import subprocess
import unittest
from unittest import mock
from datetime import datetime, timedelta, timezone

from factory import awake, lease
from factory.errors import Die
from factory.host import GitError
from factory.ports import Unverified, verdicts_in
from factorytest import config
from fakes import FakeOrca
from line import claim, has_work, recover
from linerig import BuilderRig

BRANCH = "factory/7-add-thing"
SUMMARY = "Adds the thing.\n\nNeeds: a cleanup pass on my own diff → deslop\nChecked: nothing found\n"


class RecoverTest(unittest.TestCase):
	@classmethod
	def setUpClass(cls):
		cls.rig = BuilderRig()

	@classmethod
	def tearDownClass(cls):
		cls.rig.close()

	def setUp(self):
		rig = self.rig
		rig.reset()
		self.gh, self.ctx, self.orca = rig.gh, rig.ctx, FakeOrca()
		self.claimed = datetime.now(timezone.utc).replace(microsecond=0)
		self.ctx.runs.write_text("", encoding="utf-8")
		for p in [self.ctx.state_dir / "summary-7.md", self.ctx.state_dir / "nhip" / "awake", *(self.ctx.state_dir / "nhip").glob("*.lease")]:
			p.unlink(missing_ok=True)
		rig.git("checkout", "-q", "-f", "main")
		rig.quietly("worktree", "remove", "--force", (rig.repo.tmp / "bot-builder-opus-1").as_posix())
		rig.quietly("branch", "-D", BRANCH)
		rig.quietly("push", "-q", "origin", "--delete", BRANCH)
		rig.quietly("update-ref", "-d", f"refs/remotes/origin/{BRANCH}")
		self.gh.add_issue(number=7, title="Add the thing", labels=["factory:building", "builder:opus", "routed:escalated", "size:M"])
		self.log("builder-opus", "issue#7", "claimed", self.claimed, ws="bot-builder-opus-1")

	def log(self, station: str, ref: str, result: str, when: datetime, ws: str = "") -> None:
		line = {"time": f"{when:%Y-%m-%dT%H:%M:%SZ}", "station": station, "ref": ref, "result": result, **({"ws": ws} if ws else {})}
		with open(self.ctx.runs, "a", encoding="utf-8", newline="\n") as f:
			f.write(json.dumps(line) + "\n")

	def push_work(self) -> str:
		"""The dead builder's branch with one commit, pushed to origin; returns its HEAD."""
		self.rig.fresh_branch(BRANCH)
		sha = self.rig.commit()
		self.rig.git("push", "-q", "origin", BRANCH)
		self.rig.git("checkout", "-q", "main")
		return sha

	def recover(self, after: timedelta = timedelta(hours=2)) -> int:
		building = self.rig.tracker.query("building", ["builder:opus"], trusted_only=False)
		return recover.recover(self.ctx, self.rig.tracker, self.rig.forge, "opus", building, now=self.claimed + after, orca=self.orca)

	def runs(self, result: str) -> list[dict]:
		return [json.loads(x) for x in self.ctx.runs.read_text(encoding="utf-8").splitlines() if f'"{result}"' in x]

	def test_a_builder_gone_sends_the_issue_back_to_ready_and_keeps_its_branch(self):
		self.push_work()
		self.assertEqual(1, self.recover())
		self.assertEqual({"factory:ready", "builder:opus", "routed:escalated", "size:M"}, self.gh.labels(7))
		comment = self.gh.comments(7)[-1]
		self.assertIn(f"Builder·opus claimed this at {self.claimed:%Y-%m-%dT%H:%M:%SZ} and is gone", comment)
		self.assertIn("no run of builder-opus holds a lease", comment)
		self.assertIn(f"The branch `{BRANCH}` is kept on origin", comment)
		self.assertTrue(self.rig.remote_has(BRANCH))
		self.assertEqual("ready", self.runs("recovered")[0]["place"])

	def test_a_builder_alive_but_quiet_within_the_limit_changes_nothing(self):
		self.push_work()
		self.assertEqual(0, self.recover(after=timedelta(minutes=40)))
		self.assertIn("factory:building", self.gh.labels(7))
		self.assertEqual([], self.gh.comments(7))

	def beat(self, *after: timedelta) -> None:
		for t in after:
			awake.beat(self.ctx.state_dir, int((self.claimed + t).timestamp()), self.fail)

	def test_after_the_computer_was_off_the_quiet_time_counts_from_the_return(self):
		self.push_work()
		day = timedelta(days=1)
		self.beat(timedelta(minutes=5), day)
		self.assertEqual(0, self.recover(after=day))
		self.beat(*(day + timedelta(minutes=m) for m in (15, 30, 44, 45)))
		self.assertEqual(0, self.recover(after=day + timedelta(minutes=44)))
		self.assertIn("factory:building", self.gh.labels(7))
		self.assertEqual(1, self.recover(after=day + timedelta(minutes=45)))
		self.assertIn("factory:ready", self.gh.labels(7))
		self.assertIn(f"nothing moved since {self.claimed:%Y-%m-%dT%H:%M:%SZ}", self.gh.comments(7)[-1])

	def test_before_the_first_tick_after_the_return_nothing_is_recovered(self):
		self.push_work()
		self.beat(timedelta(minutes=5))
		self.assertEqual(0, self.recover(after=timedelta(days=1)))

	def use_table(self, text: str) -> None:
		entry = self.rig.repo.add_entry(stations=text)
		self.addCleanup(shutil.rmtree, entry)
		self.ctx = self.rig.repo.ctx()

	def test_the_PCs_table_names_the_leases_of_the_lane(self):
		row = "mine\tDinesh\tB\topus:opus\thigh\t0 8 * * *\t10\t-\tbuilder-opus\t-\n"
		self.use_table(row)
		self.push_work()
		lease.write(self.ctx.state_dir, "mine", 1, 1, "auto-1", "opus")
		self.assertEqual(0, self.recover())
		(self.ctx.state_dir / "nhip" / "mine.lease").unlink()
		lease.write(self.ctx.state_dir, "build-opus", 1, 1, "auto-1", "opus")
		self.assertEqual(1, self.recover())

	def test_a_lease_of_a_station_the_program_dropped_may_be_the_lanes(self):
		self.use_table("old-build\tDinesh\t=\topus:opus\thigh\t0 8 * * *\t=\t=\t=\t=\n")
		self.push_work()
		lease.write(self.ctx.state_dir, "old-build", 1, 1, "auto-1", "opus")
		self.assertEqual(0, self.recover())

	def test_a_table_that_cannot_be_read_is_reported_and_recovers_nothing(self):
		self.push_work()
		log = self.ctx.logs / "errors.log"
		for name, text in (("no-such.tsv", None), ("bad.tsv", "short\trow\n")):
			with self.subTest(name=name):
				log.unlink(missing_ok=True)
				table = self.rig.repo.tmp / name
				if text:
					table.write_text(text, encoding="utf-8")
				self.ctx = dataclasses.replace(self.ctx, table_file=table)
				with self.assertRaisesRegex(Die, f"recovery of lane opus stopped: the station table .*{name} cannot be read"):
					self.recover()
				self.assertIn(name, log.read_text(encoding="utf-8"))
				self.assertIn("factory:building", self.gh.labels(7))

	def test_a_lease_of_the_lane_means_its_run_may_be_alive(self):
		lease.write(self.ctx.state_dir, "build-opus", 1, 1, "auto-1", "opus")
		self.assertEqual(0, self.recover())
		self.assertIn("factory:building", self.gh.labels(7))

	def test_an_issue_the_factory_did_not_claim_is_left_alone(self):
		self.ctx.runs.write_text("", encoding="utf-8")
		self.assertEqual(0, self.recover())
		self.assertIn("factory:building", self.gh.labels(7))

	def test_a_recent_change_in_the_workspace_keeps_the_builder_alive(self):
		ws = self.rig.repo.tmp / "bot-builder-opus-1"
		self.rig.git("worktree", "add", "-q", "-b", BRANCH, ws.as_posix(), "main")
		(ws / "draft.txt").write_text("half done\n", encoding="utf-8")
		self.assertEqual("", recover.gone(self.ctx, "opus", "7", datetime.now(timezone.utc) + timedelta(minutes=30)))
		self.assertIn("its workspace bot-builder-opus-1", recover.gone(self.ctx, "opus", "7", datetime.now(timezone.utc) + timedelta(hours=1)))

	def test_the_clean_workspace_folder_itself_is_no_sign_of_life(self):
		"""`factory cleanup` touches the folder of a workspace it keeps."""
		ws = self.rig.repo.tmp / "bot-builder-opus-1"
		self.rig.git("worktree", "add", "-q", "-b", BRANCH, ws.as_posix(), "main")
		later = self.claimed + timedelta(hours=1)
		os.utime(ws, (later.timestamp(), later.timestamp()))
		self.assertIn("its workspace bot-builder-opus-1", recover.gone(self.ctx, "opus", "7", later + timedelta(minutes=30)))

	def test_a_pushed_branch_that_passed_the_gate_gets_its_PR_instead(self):
		"""The second case of #56: Orca closed the chat after the gate passed, before open-pr ran."""
		sha = self.push_work()
		self.log("gate", sha, "pass", self.claimed)
		self.gh.add_status(sha, "success")
		(self.ctx.state_dir / "summary-7.md").write_text(SUMMARY, encoding="utf-8")
		self.assertEqual(1, self.recover())
		pr = self.gh.items[8]
		self.assertEqual((BRANCH, {"factory:review", "builder:opus", "size:M"}), (pr["head_ref"], self.gh.labels(8)))
		self.assertIn("factory:review", self.gh.labels(7))
		self.assertIn("finished the run and opened PR #8", self.gh.comments(7)[-1])
		self.assertEqual("review", self.runs("recovered-pr")[0]["place"])

	def test_an_open_PR_on_the_branch_is_left_to_its_own_flow(self):
		sha = self.push_work()
		self.gh.add_pr(title="Add the thing", labels=["factory:building", "builder:opus"], branch=BRANCH, sha=sha)
		self.assertEqual(0, self.recover())
		self.assertIn("factory:building", self.gh.labels(7))
		self.assertEqual([], self.gh.comments(7))

	def test_without_the_Nhip_scheduler_there_is_no_lease_evidence_so_nothing_moves(self):
		with mock.patch.dict(self.ctx.cfg._values, {"FACTORY_SCHEDULER": "stations"}):
			self.assertEqual(0, self.recover())
		self.assertIn("factory:building", self.gh.labels(7))

	def test_a_PR_that_cannot_be_opened_falls_back_to_ready(self):
		sha = self.push_work()
		self.log("gate", sha, "pass", self.claimed)
		self.gh.add_status(sha, "success")  # but the dead builder wrote no summary
		self.recover()
		self.assertIn("factory:ready", self.gh.labels(7))
		self.assertIn("could not open the PR", self.gh.comments(7)[-1])
		self.assertNotIn(8, self.gh.items)

	def test_a_green_branch_whose_summary_lacks_the_checked_line_falls_back_to_ready(self):
		"""#234: nobody has checked the dead builder's diff."""
		self.gated_work()
		(self.ctx.state_dir / "summary-7.md").write_text("Adds the thing.\n\nNeeds: tests → by hand\n", encoding="utf-8")
		self.assertEqual(1, self.recover())
		self.assertIn("factory:ready", self.gh.labels(7))
		self.assertIn("has no `Checked: ", self.gh.comments(7)[-1])
		self.assertNotIn(8, self.gh.items)

	def test_the_dead_workspace_is_removed_when_its_work_is_pushed(self):
		self.push_work()
		ws = self.rig.repo.tmp / "bot-builder-opus-1"
		self.rig.git("worktree", "add", "-q", ws.as_posix(), BRANCH)
		self.recover()
		self.assertFalse(ws.exists())
		self.assertIn("Its workspace bot-builder-opus-1 goes through `factory cleanup`", self.gh.comments(7)[-1])
		self.assertTrue(self.rig.remote_has(BRANCH))

	def test_a_dead_workspace_with_unsaved_work_stays_and_lets_go_of_the_branch(self):
		self.push_work()
		ws = self.rig.repo.tmp / "bot-builder-opus-1"
		self.rig.git("worktree", "add", "-q", ws.as_posix(), BRANCH)
		(ws / "draft.txt").write_text("half done\n", encoding="utf-8")
		self.recover(after=timedelta(days=1))
		self.assertTrue((ws / "draft.txt").is_file())
		head = subprocess.run(["git", "-C", str(ws), "rev-parse", "--abbrev-ref", "HEAD"], capture_output=True, text=True).stdout
		self.assertEqual("HEAD", head.strip())  # the next claim can check the branch out

	def test_a_dead_workspace_that_never_pushed_lets_go_of_the_branch_too(self):
		ws, other = self.rig.repo.tmp / "bot-builder-opus-1", self.rig.repo.tmp / "next-claim"
		self.rig.git("worktree", "add", "-q", "-b", BRANCH, ws.as_posix(), "main")
		(ws / "draft.txt").write_text("half done\n", encoding="utf-8")
		self.assertEqual(1, self.recover(after=timedelta(days=1)))
		self.assertTrue((ws / "draft.txt").is_file())
		self.rig.git("worktree", "add", "-q", "--detach", other.as_posix(), "main")
		self.addCleanup(self.rig.quietly, "worktree", "remove", "--force", other.as_posix())
		r = subprocess.run(["git", "-C", str(other), "switch", "-C", BRANCH, "origin/main"], capture_output=True, text=True)
		self.assertEqual(0, r.returncode, r.stderr)  # PLAYBOOK builder step 2 of the next claim

	def test_a_changed_file_with_a_non_ascii_name_is_a_sign_of_life(self):
		ws = self.rig.repo.tmp / "bot-builder-opus-1"
		self.rig.git("worktree", "add", "-q", "-b", BRANCH, ws.as_posix(), "main")
		draft = ws / "bản nháp.txt"
		draft.write_text("half done\n", encoding="utf-8")
		later = self.claimed + timedelta(hours=1)
		os.utime(draft, (later.timestamp(), later.timestamp()))
		self.assertEqual("", recover.gone(self.ctx, "opus", "7", later + timedelta(minutes=30)))

	def test_a_claim_that_already_ended_is_not_the_factorys_any_more(self):
		"""A person moved the issue to building after the factory's claim had opened its PR or been recovered."""
		for station, ref, result in (("builder-opus", "pr#8", "opened"), ("builder-opus", "issue#7", "recovered")):
			with self.subTest(result):
				self.ctx.runs.write_text("", encoding="utf-8")
				self.log("builder-opus", "issue#7", "claimed", self.claimed, ws="bot-builder-opus-1")
				self.log(station, ref, result, self.claimed, ws="bot-builder-opus-1")
				self.assertEqual(0, self.recover())

	def gated_work(self) -> str:
		sha = self.push_work()
		self.log("gate", sha, "pass", self.claimed)
		self.gh.add_status(sha, "success")
		(self.ctx.state_dir / "summary-7.md").write_text(SUMMARY, encoding="utf-8")
		return sha

	def test_a_branch_deleted_on_origin_is_not_pushed_work(self):
		self.gated_work()
		other = self.rig.repo.tmp / "elsewhere"
		subprocess.run(["git", "clone", "-q", self.rig.git("remote", "get-url", "origin").strip(), str(other)], check=True)
		subprocess.run(["git", "-C", str(other), "push", "-q", "origin", "--delete", BRANCH], check=True)
		self.assertEqual(1, self.recover())
		self.assertIn("factory:ready", self.gh.labels(7))
		self.assertNotIn(8, self.gh.items)

	def test_a_PR_github_refuses_falls_back_to_ready(self):
		self.gated_work()
		self.gh.fail("POST", "/pulls", 422)
		self.assertEqual(1, self.recover())
		self.assertIn("factory:ready", self.gh.labels(7))
		self.assertIn("could not open the PR", self.gh.comments(7)[-1])

	def test_a_PR_left_without_a_stage_is_finished_on_the_next_pass(self):
		sha = self.gated_work()
		self.gh.add_pr(title="Add the thing", labels=["builder:opus"], branch=BRANCH, sha=sha)
		self.assertEqual(1, self.recover())
		self.assertIn("factory:review", self.gh.labels(8))
		self.assertIn("factory:review", self.gh.labels(7))

	def test_has_work_recovers_a_full_lane_while_the_review_queue_is_full(self):
		self.ctx.runs.write_text("", encoding="utf-8")
		self.log("builder-opus", "issue#7", "claimed", self.claimed - timedelta(hours=2))
		for _ in range(4):
			self.gh.add_pr(labels=["factory:review", "builder:opus"])
		limited = dataclasses.replace(self.ctx, cfg=config(FACTORY_REVIEW_QUEUE_MAX="4"))
		self.assertEqual(1, has_work.run(limited, self.rig.tracker, self.rig.forge, ["opus"]))
		self.assertIn("factory:ready", self.gh.labels(7))

	def test_has_work_recovers_a_full_lane_and_reports_the_work(self):
		self.ctx.runs.write_text("", encoding="utf-8")
		self.log("builder-opus", "issue#7", "claimed", self.claimed - timedelta(hours=2))
		with contextlib.redirect_stdout(io.StringIO()):
			self.assertEqual(0, has_work.run(self.ctx, self.rig.tracker, self.rig.forge, ["opus"]))
		self.assertIn("factory:ready", self.gh.labels(7))

	def sent_back(self, claimed: datetime | None = None) -> str:
		"""PR 8 of issue 7, sent back once and claimed again in bot-builder-opus-1; returns its pushed HEAD."""
		sha = self.push_work()
		self.gh.add_pr(number=8, title="Add the thing", labels=["factory:building", "builder:opus", "size:M", "routed:escalated"], branch=BRANCH, sha=sha)
		self.gh.add_comment(8, f"<!-- factory:review:changes sha={sha} -->\n### review · changes\n\nFix it.")
		self.ctx.runs.write_text("", encoding="utf-8")
		start = claimed or self.claimed
		self.log("builder-opus", "issue#7", "claimed", start - timedelta(hours=3), ws="bot-builder-opus-0")
		self.log("builder-opus", "pr#8", "opened", start - timedelta(hours=2), ws="bot-builder-opus-0")
		self.log("builder-opus", "pr#8", "claimed-rework", start, ws="bot-builder-opus-1")
		return sha

	def recover_rework(self, after: timedelta = timedelta(hours=2)) -> int:
		return recover.recover_rework(self.ctx, self.rig.tracker, self.rig.forge, "opus", now=self.claimed + after, orca=self.orca)

	def assert_untouched(self) -> None:
		self.assertIn("factory:building", self.gh.labels(8))
		self.assertEqual(1, len(self.gh.comments(8)))
		self.assertEqual([], self.runs("recovered"))

	def test_has_work_sends_a_PR_whose_builder_is_gone_back_to_rework_and_the_next_claim_takes_it(self):
		self.sent_back(self.claimed - timedelta(hours=2))
		returns = len(verdicts_in(self.rig.forge.comments("8")))
		roomy = dataclasses.replace(self.ctx, cfg=config(FACTORY_WIP_OPUS="5"))
		with contextlib.redirect_stdout(io.StringIO()) as out:
			self.assertEqual(0, has_work.run(roomy, self.rig.tracker, self.rig.forge, ["opus"]))
		self.assertEqual("rework\n", out.getvalue())
		self.assertEqual({"factory:rework", "builder:opus", "size:M", "routed:escalated"}, self.gh.labels(8))
		self.assertIn("factory:building", self.gh.labels(7))
		self.assertEqual(2, len(self.gh.comments(8)))
		self.assertIn("Builder·opus claimed this", self.gh.comments(8)[-1])
		self.assertEqual(returns, len(verdicts_in(self.rig.forge.comments("8"))))
		line = self.runs("recovered")[0]
		self.assertEqual(("builder-opus", "pr#8", "build"), (line["station"], line["ref"], line["place"]))
		self.assertTrue(self.rig.remote_has(BRANCH))
		got = claim.claim(self.ctx, self.rig.tracker, self.rig.forge, "opus")
		self.assertEqual(("rework", "8", "7"), (got.mode, got.pr, got.issue))

	def test_a_sent_back_PR_with_a_live_lease_or_a_recent_move_is_left_alone(self):
		self.sent_back()
		self.assertEqual(0, self.recover_rework(after=timedelta(minutes=44)))
		lease.write(self.ctx.state_dir, "build-opus", 1, 1, "auto-1", "opus")
		self.assertEqual(0, self.recover_rework())
		self.assert_untouched()

	def test_a_sent_back_PR_keeps_its_builder_after_the_computer_was_off(self):
		self.sent_back()
		day = timedelta(days=1)
		self.beat(timedelta(minutes=5), day)
		self.assertEqual(0, self.recover_rework(after=day + timedelta(minutes=10)))
		self.assert_untouched()

	def test_a_PR_at_building_without_an_open_claim_of_this_lane_is_left_alone(self):
		after_claim = {
			"never claimed": None,
			"claimed last by the other lane": ("builder-sonnet", "claimed-rework"),
			"opened again since": ("builder-opus", "opened"),
			"recovered since": ("builder-opus", "recovered"),
			"moved by hand since": ("stage", "building"),
		}
		self.sent_back()
		log = self.ctx.runs.read_text(encoding="utf-8")
		for case, line in after_claim.items():
			with self.subTest(case):
				self.ctx.runs.write_text(log if line else "", encoding="utf-8")
				if line:
					self.log(line[0], "pr#8", line[1], self.claimed)
				self.assertEqual(0, self.recover_rework())
				self.assertIn("factory:building", self.gh.labels(8))
				self.assertEqual(1, len(self.gh.comments(8)))

	def test_a_PR_whose_issue_waits_for_a_person_is_left_alone(self):
		for state in ("open", "closed"):
			with self.subTest(state):
				self.setUp()
				self.sent_back()
				self.rig.tracker.set_stage("7", "needs-human")
				self.gh.items[7]["state"] = state
				self.assertEqual(0, self.recover_rework())
				self.assert_untouched()

	def test_a_PR_whose_number_is_a_closed_issue_or_a_pull_request_still_goes_back_to_rework(self):
		"""#193: a verdict leaves those at their stage, so that stage does not say that the PR waits for a person."""
		for case, change in (("closed", {"open": False}), ("pull request", {"is_change": True})):
			with self.subTest(case):
				self.setUp()
				self.sent_back()
				self.rig.tracker.set_stage("7", "approved")
				item = dataclasses.replace(self.rig.tracker.get("7"), **change)
				with mock.patch.object(self.rig.tracker, "get", return_value=item):
					self.assertEqual(1, self.recover_rework())
				self.assertIn("factory:rework", self.gh.labels(8))
				self.assertIn("factory:approved", self.gh.labels(7))

	def test_the_issue_is_the_one_the_branch_names_not_the_text(self):
		self.sent_back()
		self.gh.add_issue(number=12, title="Another", labels=["factory:needs-human"])
		self.gh.items[8]["body"] = "<!-- factory:item=12 -->"
		self.assertEqual(1, self.recover_rework())
		self.assertIn("factory:rework", self.gh.labels(8))

	def test_a_PR_moved_or_closed_while_the_check_waited_for_the_lock_is_left_alone(self):
		self.sent_back()
		stale = self.rig.forge.query("building", ["builder:opus"])
		for case, change in (("moved", {"stages": frozenset({"needs-human"})}), ("closed", {"state": "closed"})):
			with self.subTest(case), mock.patch.object(self.rig.forge, "query", return_value=stale), \
					mock.patch.object(self.rig.forge, "get", return_value=dataclasses.replace(stale[0], **change)):
				self.assertEqual(0, self.recover_rework())
				self.assert_untouched()

	def test_a_sent_back_PR_stays_when_git_or_github_cannot_be_read(self):
		self.sent_back()
		with mock.patch.object(recover.host, "git", side_effect=GitError("no git")), self.assertRaises(GitError):
			self.recover_rework()
		self.gh.fail("GET", "/issues/7", 503)
		with self.assertRaises(Unverified):
			self.recover_rework()
		self.assert_untouched()

	def test_the_next_builder_starts_from_the_pushed_commits_and_the_kept_workspace_has_the_rest(self):
		pushed = self.sent_back()
		ws, other = self.rig.repo.tmp / "bot-builder-opus-1", self.rig.repo.tmp / "next-claim"
		self.rig.git("worktree", "add", "-q", ws.as_posix(), BRANCH)

		def git(where, *args: str) -> str:
			r = subprocess.run(["git", "-C", str(where), *args], capture_output=True, text=True)
			self.assertEqual(0, r.returncode, r.stderr)
			return r.stdout.strip()
		git(ws, "commit", "-q", "--allow-empty", "-m", "not pushed")
		unpushed = git(ws, "rev-parse", "HEAD")
		self.assertEqual(1, self.recover_rework(after=timedelta(days=1)))
		self.assertIn("Its workspace bot-builder-opus-1", self.gh.comments(8)[-1])
		self.assertEqual(unpushed, git(ws, "rev-parse", "HEAD"))
		self.rig.git("worktree", "add", "-q", "--detach", other.as_posix(), "main")
		self.addCleanup(self.rig.quietly, "worktree", "remove", "--force", other.as_posix())
		git(other, "checkout", "-q", BRANCH)  # what `gh pr checkout` runs when the branch exists here
		git(other, "merge", "-q", "--ff-only", f"origin/{BRANCH}")
		self.assertEqual(pushed, git(other, "rev-parse", "HEAD"))

	def unfinished(self, *steps: tuple[str, ...], solved: bool = False) -> dict[str, bytes]:
		"""bot-builder-opus-1 on the branch, with an unpushed commit, a new file and git stopped halfway through the last of
		`steps`; `solved`: its conflict is resolved, not committed. Returns `files`."""
		ws, main = self.rig.repo.tmp / "bot-builder-opus-1", self.rig.git("rev-parse", "main").strip()
		self.addCleanup(self.rig.git, "reset", "-q", "--hard", main)
		self.rig.git("worktree", "add", "-q", ws.as_posix(), BRANCH)
		for where, text in ((self.rig.repo.root, "main's\n"), (ws, "the builder's\n")):
			(where / "both.txt").write_text(text, encoding="utf-8", newline="\n")
			for args in (("add", "both.txt"), ("commit", "-q", "-m", text.strip())):
				subprocess.run(["git", "-C", str(where), *args], check=True)
		for step in steps:
			subprocess.run(["git", "-C", str(ws), *step], capture_output=True)
		(ws / "new.txt").write_text("not added\n", encoding="utf-8")
		if solved:
			(ws / "both.txt").write_text("both\n", encoding="utf-8", newline="\n")
			subprocess.run(["git", "-C", str(ws), "add", "both.txt"], check=True)
		elif steps[-1][0] != "bisect":
			self.assertIn(b"<<<<<<<", (ws / "both.txt").read_bytes())
		return self.files()

	def files(self) -> dict[str, bytes]:
		ws = self.rig.repo.tmp / "bot-builder-opus-1"
		status = subprocess.run(["git", "-C", str(ws), "status", "--porcelain"], capture_output=True, check=True).stdout
		return {"git status": status} | {f.relative_to(ws).as_posix(): f.read_bytes() for f in ws.rglob("*") if f.is_file() and f.name != ".git"}

	def errors(self) -> str:
		log = self.ctx.logs / "errors.log"
		return log.read_text(encoding="utf-8") if log.exists() else ""

	def test_a_workspace_in_the_middle_of_a_merge_or_a_rebase_keeps_its_files_and_lets_go_of_the_branch(self):
		states = {
			"merge": ([("merge", "main")], False),
			"merge, solved": ([("merge", "main")], True),
			"rebase": ([("rebase", "main")], False),
			"cherry-pick": ([("cherry-pick", "main")], False),
		}
		other = self.rig.repo.tmp / "next-claim"
		for work, number, stage in (("PR", 8, "rework"), ("issue", 7, "ready")):
			for state, (steps, solved) in states.items():
				with self.subTest(work=work, state=state):
					self.doCleanups()
					self.setUp()
					self.addCleanup(self.rig.quietly, "worktree", "remove", "--force", other.as_posix())
					pushed = self.sent_back() if work == "PR" else self.push_work()
					before, logged = self.unfinished(*steps, solved=solved), self.errors()
					after = timedelta(days=1)
					self.assertEqual(1, self.recover_rework(after) if work == "PR" else self.recover(after))
					self.assertIn(f"factory:{stage}", self.gh.labels(number))
					self.assertEqual(before, self.files())
					self.rig.git("worktree", "add", "-q", other.as_posix(), BRANCH)
					self.assertEqual(pushed, self.rig.git("rev-parse", BRANCH).strip())
					self.assertEqual(logged, self.errors())

	def test_a_workspace_that_an_earlier_builder_left_in_a_merge_lets_go_too(self):
		"""It died after `cannot-join`; the builder that is gone now could not check the branch out."""
		pushed = self.sent_back()
		before = self.unfinished(("merge", "main"))
		later = self.rig.repo.tmp / "bot-builder-opus-2"
		self.rig.git("worktree", "add", "-q", "--detach", later.as_posix(), "main")
		self.addCleanup(self.rig.quietly, "worktree", "remove", "--force", later.as_posix())
		(later / "notes.txt").write_text("kept\n", encoding="utf-8")
		self.log("builder-opus", "pr#8", "stuck:navigator", self.claimed, ws="bot-builder-opus-1")
		self.log("builder-opus", "pr#8", "claimed-rework", self.claimed, ws="bot-builder-opus-2")
		self.assertEqual(1, self.recover_rework(timedelta(days=1)))
		self.assertEqual(before, self.files())
		self.rig.git("checkout", "-q", BRANCH)
		self.assertEqual(pushed, self.rig.git("rev-parse", "HEAD").strip())

	def test_a_branch_that_cannot_be_freed_is_logged_and_the_work_still_goes_back(self):
		self.sent_back()
		before, logged = self.unfinished(("bisect", "start", "HEAD", "HEAD~1")), self.errors()
		self.assertEqual(1, self.recover_rework(timedelta(days=1)))
		self.assertIn("factory:rework", self.gh.labels(8))
		self.assertEqual(before, self.files())
		line = self.errors()[len(logged):]
		for part in ("could not free", BRANCH, "bot-builder-opus-1", "used by worktree"):
			self.assertIn(part, line)


if __name__ == "__main__":
	unittest.main()
