"""where (#76): what happened to an item and its run, over the GitHub fake, a real git origin and a stub Orca."""
from __future__ import annotations

import contextlib
import io
import os
import subprocess
import unittest
from datetime import timezone
from unittest import mock

from factory import runlog
from factory.errors import Usage
from factory.orca import Orca
from fakegithub import Rig
from line import where

SESSION = "11111111-2222-3333-4444-555555555555"


class StubOrca:
	def __init__(self, chat=None, why="Agent not found."):
		self.asked: list[str] = []
		self._chat, self._why = chat, why

	def chat(self, session):
		self.asked.append(session)
		return (self._chat, "") if self._chat else (None, self._why)


class WhereTest(unittest.TestCase):
	@classmethod
	def setUpClass(cls):
		cls.rig = Rig()
		cls.rig.repo.publish()

	@classmethod
	def tearDownClass(cls):
		cls.rig.close()

	def setUp(self):
		self.rig.reset()
		self.gh = self.rig.gh

	def workspace(self, n: int, push: bool = True) -> str:
		"""A run's worktree on factory/<n>-work with one commit; its HEAD."""
		repo = self.rig.repo
		path = repo.tmp / f"bot-builder-opus-{n}"
		repo.git("worktree", "add", "-q", "-b", f"factory/{n}-work", str(path), "main")
		(path / "change.txt").write_text("x", encoding="utf-8")
		repo.git("add", "change.txt", cwd=path)
		repo.git("commit", "-qm", "work", cwd=path)
		if push:
			repo.git("push", "-q", "origin", f"factory/{n}-work", cwd=path)
		return repo.git("rev-parse", "HEAD", cwd=path).strip()

	def log(self, station: str, ref: str, result: str, session: str | None = SESSION):
		env = {"ORCA_AGENT_SESSION_ID": session} if session else {}
		with mock.patch.dict(os.environ, env):
			if not session:
				os.environ.pop("ORCA_AGENT_SESSION_ID", None)
			runlog.append(self.rig.ctx, station, ref, result)

	def where(self, n: int, orca=None) -> dict[str, list[str]]:
		out = io.StringIO()
		with contextlib.redirect_stdout(out):
			rc = where.run(self.rig.ctx, self.rig.tracker, self.rig.forge, [str(n)], orca or StubOrca(), timezone.utc)
		self.assertEqual(0, rc)
		facts: dict[str, list[str]] = {}
		for line in out.getvalue().splitlines():
			label, text = line[:10].strip(), line[11:]
			facts.setdefault(label, []).append(text)
		return facts

	def test_claimed_pushed_gate_pass_no_change(self):
		"""The issue's unit criterion: each fact of a claimed issue with a pushed branch, a gate pass and no PR."""
		self.gh.add_issue("Fix it", labels=["factory:building", "builder:opus", "priority:high"], number=41)
		head = self.workspace(41)
		self.log("builder-opus", "issue#41", "claimed")
		self.log("gate", head, "pass")
		orca = StubOrca({"state": "done", "title": "Build (Opus) run 1", "said": "I opened nothing yet.", "updated": 1_700_000_000_000})
		got = self.where(41, orca)
		self.assertEqual(["building · lane builder:opus · priority high"], got["stage"])
		self.assertRegex(got["claimed"][0], r"^builder-opus at \d{4}-\d\d-\d\d \d\d:\d\d:\d\d \+0000 \(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ\) \(claimed\)")
		self.assertRegex(got["workspace"][0], rf"bot-builder-opus-41 on factory/41-work: clean, pushed · HEAD {head[:12]}$")
		self.assertRegex(got["gate"][0], rf"^pass at .* on {head[:12]}$")
		self.assertEqual(["none open, none merged for this item"], got["change"])
		self.assertEqual([SESSION], orca.asked)
		self.assertEqual([f"orca_session_id:{SESSION} · done · Build (Opus) run 1 · updated 2023-11-14 22:13:20 +0000 (2023-11-14T22:13:20Z)"], got["chat"])
		self.assertEqual(["I opened nothing yet."], got["last said"])
		self.assertEqual(2, len(got["log"]))

	def test_a_pull_request_is_followed_to_its_item(self):
		"""#278: `where <PR>` read as if nobody had worked on it."""
		self.gh.add_issue("Fix it", labels=["factory:review", "builder:opus"], number=76)
		self.gh.add_pr(number=108, title="The fix", labels=["factory:review"], branch="factory/76-fix")
		got = self.where(108)
		self.assertEqual(["108 is a pull request; its item is 76"], got["asked"])
		self.assertRegex(got["item"][0], r"^#76 Fix it · open")
		self.assertRegex(got["change"][0], r"^#108 open · review")
		self.assertNotIn("asked", self.where(76))

	def test_a_pull_request_that_names_no_item_is_said_to_be_one(self):
		self.gh.add_pr(number=109, title="By hand", branch="by-hand", body="")
		self.assertEqual(["109 is a pull request that names no item"], self.where(109)["asked"])

	def test_a_word_that_is_no_item_is_a_usage_error(self):
		"""#278"""
		for word in ("--help", "abc", "", "#", "12x"):
			with self.subTest(word), self.assertRaises(Usage):
				where.run(self.rig.ctx, self.rig.tracker, self.rig.forge, [word], StubOrca())

	def test_a_ready_issue_without_a_builder_label_shows_the_lane_that_takes_it(self):
		"""#278: `lane none` is the usual case since #139."""
		for n, size, lane in ((44, "size:S", "sonnet"), (45, "size:M", "opus")):
			self.gh.add_issue("Next", labels=["factory:ready", size], number=n)
			self.assertEqual([f"ready · lane {lane} (worked out: no label sets it) · priority normal"], self.where(n)["stage"])
		self.gh.add_issue("Later", labels=["factory:idea"], number=46)
		self.assertEqual(["idea · lane none · priority normal"], self.where(46)["stage"])

	def test_uncommitted_and_unpushed_work_is_named(self):
		self.gh.add_issue("Fix it", labels=["factory:building", "builder:opus"], number=42)
		self.workspace(42, push=False)
		path = self.rig.repo.tmp / "bot-builder-opus-42"
		(path / "more.txt").write_text("y", encoding="utf-8")
		self.log("builder-opus", "issue#42", "claimed")
		got = self.where(42)
		self.assertIn("1 uncommitted change(s), origin has no such branch", got["workspace"][0])
		self.assertRegex(got["gate"][0], r"^no gate run in the run log on [0-9a-f]{12}$")

	def test_local_commits_ahead_of_origin(self):
		self.gh.add_issue("Fix it", labels=["factory:building", "builder:opus"], number=43)
		self.workspace(43)
		path = self.rig.repo.tmp / "bot-builder-opus-43"
		self.rig.repo.git("commit", "-q", "--allow-empty", "-m", "more", cwd=path)
		self.log("builder-opus", "issue#43", "claimed")
		self.assertIn("clean, 1 ahead and 0 behind origin", self.where(43)["workspace"][0])

	def test_a_dropped_runs_chat_is_named_after_a_later_run(self):
		"""Run A claims, passes the gate and stops; run B goes on without claiming. A's chat says why it stopped."""
		self.gh.add_issue("Fix it", labels=["factory:building", "builder:opus"], number=51)
		head = self.workspace(51)
		self.log("builder-opus", "issue#51", "claimed", "run-a")
		self.log("gate", head, "pass", "run-a")
		self.log("builder-opus", "issue#51", "opened", "run-b")
		orca = StubOrca({"state": "done", "title": "", "said": "Out of tokens.", "updated": None})
		got = self.where(51, orca)
		self.assertEqual(["run-b", "run-a"], orca.asked)
		self.assertEqual(["orca_session_id:run-b · done", "orca_session_id:run-a · done"], got["chat"])
		self.assertEqual(["Out of tokens."] * 2, got["last said"])
		self.assertEqual(["run-a", "run-a", "run-b"], [line.split("chat ")[1] for line in got["log"]])

	def test_lines_and_chats_past_the_limit_are_counted_not_dropped_silently(self):
		self.gh.add_issue("Fix it", labels=["factory:building", "builder:opus"], number=52)
		for n in range(where.HISTORY + 3):
			self.log("builder-opus", "issue#52", "claimed", f"run-{n}" if n < 7 else "run-7")
		orca = StubOrca()
		got = self.where(52, orca)
		self.assertEqual("3 earlier lines not shown", got["log"][0])
		self.assertEqual(where.HISTORY + 1, len(got["log"]))
		self.assertEqual(["run-7", "run-6", "run-5", "run-4", "run-3"], orca.asked)
		self.assertEqual([f"orca_session_id:run-{n} · not asked, older than the latest 5" for n in (2, 1, 0)], got["chat"][5:])

	def test_a_worktree_left_after_the_merge_is_not_called_unpushed(self):
		self.gh.add_issue("Done", labels=["factory:approved", "builder:opus"], number=53, state="closed")
		head = self.workspace(53, push=False)
		self.gh.add_pr("Done", labels=["factory:approved"], branch="factory/53-work", sha=head, state="closed",
			merged_at="2026-01-01T00:00:00Z", number=54)
		self.assertRegex(self.where(53)["workspace"][0], rf": clean, merged as #54; its branch is gone from origin · HEAD {head[:12]}$")

	def lose_origin(self):
		repo = self.rig.repo
		url = repo.git("remote", "get-url", "origin").strip()
		repo.git("remote", "set-url", "origin", (repo.tmp / "gone.git").as_posix())
		self.addCleanup(repo.git, "remote", "set-url", "origin", url)

	def test_an_unreachable_origin_hides_only_the_comparison(self):
		self.gh.add_issue("Fix it", labels=["factory:building", "builder:opus"], number=55)
		head = self.workspace(55)
		(self.rig.repo.tmp / "bot-builder-opus-55" / "more.txt").write_text("y", encoding="utf-8")
		self.lose_origin()
		self.assertRegex(self.where(55)["workspace"][0],
			rf": 1 uncommitted change\(s\), unknown \(cannot reach origin: fatal: .*gone\.git.*\) · HEAD {head[:12]}$")

	def test_an_open_change_is_found_without_origin_or_a_worktree(self):
		self.gh.add_issue("Fix it", labels=["factory:review", "builder:opus"], number=56)
		self.gh.add_pr("Fix it", labels=["factory:review"], branch="factory/56-work", number=57)
		self.lose_origin()
		got = self.where(56)
		self.assertRegex(got["change"][0], r"^#57 open · review")
		self.assertTrue(got["branch"][0].startswith("unknown (cannot reach origin: fatal: "), got["branch"])

	def test_an_unreadable_change_is_said_on_every_row_built_without_it(self):
		"""The rework claim is logged on the PR: with the forge down, the issue's older claim is not the item's last word."""
		self.gh.add_issue("Fix it", labels=["factory:building", "builder:opus"], number=62)
		self.gh.add_pr("Fix it", labels=["factory:building"], branch="factory/62-work", number=63)
		self.log("builder-opus", "issue#62", "claimed", "run-1")
		self.log("builder-opus", "pr#63", "claimed-rework", "run-2")
		got = self.where(62)
		self.assertRegex(got["claimed"][0], r"\(claimed-rework\)(?!.*unknown)")
		self.gh.fail("GET", "/pulls", 503)
		got = self.where(62)
		self.assertRegex(got["claimed"][0], r"\(claimed\).* · a later claim on its PR is unknown \(the change could not be read\)$")
		self.assertRegex(got["log"][0], r"^unknown \(lines logged on the item's PR: .*503")
		self.assertRegex(got["chat"][-1], r"^unknown \(chats logged on the item's PR: the change could not be read\)$")

	def test_no_claim_found_without_the_change_is_not_no_claim(self):
		self.gh.add_issue("Fix it", labels=["factory:building", "builder:opus"], number=64)
		self.gh.fail("GET", "/pulls", 503)
		got = self.where(64)
		self.assertEqual(["unknown (no claim of issue#64 in the run log; a claim on its PR is unknown: the change could not be read)"], got["claimed"])
		self.assertEqual(["unknown (chats logged on the item's PR: the change could not be read)"], got["chat"])

	def test_worktrees_git_cannot_list_are_unknown_not_none(self):
		self.gh.add_issue("Fix it", labels=["factory:building", "builder:opus"], number=65)
		self.workspace(65)
		git = where.host.git
		def failing(repo, *args, **kw):
			return subprocess.CompletedProcess([], 128, "", "fatal: no worktrees today") if args[0] == "worktree" else git(repo, *args, **kw)
		with mock.patch.object(where.host, "git", failing):
			got = self.where(65)
		self.assertEqual(["unknown (git worktree list: fatal: no worktrees today)"], got["workspace"])
		self.assertRegex(got["branch"][0], r"^factory/65-work on origin at ")

	def test_the_branch_names_a_merged_changes_item_before_its_body(self):
		self.gh.add_issue("Done", labels=["factory:approved", "builder:opus"], number=58, state="closed")
		self.gh.add_pr("Done", body="Closes #58", branch="factory/58-work", state="closed", merged_at="2026-01-01T00:00:00Z", number=59)
		self.gh.add_pr("Other", body="Closes #58", branch="factory/60-work", state="closed", merged_at="2026-01-02T00:00:00Z", number=61)
		self.assertRegex(self.where(58)["change"][0], r"^#59 merged")

	def test_what_cannot_be_read_is_unknown_with_why(self):
		"""No item on the tracker, no claim, no branch, no chat: every fact says it is unknown and why."""
		got = self.where(44)
		self.assertTrue(got["stage"][0].startswith("unknown (the tracker did not answer"), got["stage"])
		self.assertEqual(["unknown (no claim of issue#44 in the run log)"], got["claimed"])
		self.assertEqual(["none (no branch of this item found)"], got["workspace"])
		self.assertEqual(["unknown (no branch head to look up)"], got["gate"])
		self.assertEqual(["unknown (no claim in the run log)"], got["chat"])

	def test_a_claim_from_before_session_ids_names_no_chat(self):
		self.gh.add_issue("Old", labels=["factory:building", "builder:opus"], number=45)
		self.log("builder-opus", "issue#45", "claimed", session=None)
		orca = StubOrca()
		got = self.where(45, orca)
		self.assertEqual(["unknown (the claim line names no chat (written before #76, or outside an Orca chat))"], got["chat"])
		self.assertEqual([], orca.asked)

	def test_orca_not_knowing_the_chat_says_why(self):
		self.gh.add_issue("Fix it", labels=["factory:building", "builder:opus"], number=46)
		self.log("builder-opus", "issue#46", "claimed")
		got = self.where(46, StubOrca(why="orca agent show: Agent not found."))
		self.assertEqual([f"unknown (orca_session_id:{SESSION}; orca agent show: Agent not found.)"], got["chat"])

	def test_a_merged_change_and_its_rework_claim(self):
		"""Workspace and branch gone after the merge: the change gives the head, and the rework claim (logged on the PR) counts."""
		self.gh.add_issue("Done", labels=["factory:approved", "builder:opus"], number=47, state="closed")
		pr = self.gh.add_pr("Done", labels=["factory:approved"], body="Closes #47", branch="factory/47-work",
			state="closed", merged_at="2026-01-01T00:00:00Z", number=48)
		head = self.gh.items[pr]["head_sha"]
		self.log("builder-opus", "issue#47", "claimed")
		self.log("builder-opus", f"pr#{pr}", "claimed-rework")
		self.log("gate", head, "pass")
		got = self.where(47)
		self.assertIn("(claimed-rework)", got["claimed"][0])
		self.assertEqual(["none (no worktree has factory/47-work checked out)"], got["workspace"])
		self.assertRegex(got["gate"][0], rf"^pass at .* on {head[:12]}$")
		self.assertRegex(got["change"][0], rf"^#{pr} merged · approved · factory/checks none on {head[:12]}")


def _done(stdout: str) -> subprocess.CompletedProcess:
	return subprocess.CompletedProcess([], 0, stdout, "")


class OrcaChatTest(unittest.TestCase):
	"""Orca.chat reads `orca agent show`, and `orca agent read` for a chat open nowhere."""

	def orca(self, *answers: str) -> Orca:
		o = Orca("orca")
		o.run = mock.Mock(side_effect=[_done(a) for a in answers])
		return o

	def test_an_open_chat(self):
		o = self.orca('{"ok":true,"result":{"places":[{"state":"working","title":"Build","lastAssistantMessage":"On it.","updatedAt":5}]}}')
		self.assertEqual(({"state": "working", "title": "Build", "said": "On it.", "updated": 5}, ""), o.chat("s1"))
		self.assertEqual(("agent", "show", "orca_session_id:s1", "--json"), o.run.call_args.args)

	def test_a_chat_open_in_two_places_is_read_where_it_was_updated_last(self):
		o = self.orca('{"ok":true,"result":{"places":[{"state":"working","updatedAt":5},{"state":"done","updatedAt":9},{"state":"blocked","updatedAt":7}]}}')
		self.assertEqual("done", o.chat("s1")[0]["state"])

	def test_a_closed_chat_falls_back_to_its_history(self):
		o = self.orca('{"ok":true,"result":{"places":[]}}',
			'{"ok":true,"result":{"state":"done","entries":[{"kind":"message","role":"assistant","text":"First."},'
			'{"kind":"tool","name":"Bash"},{"kind":"message","role":"assistant","text":"Last."},{"kind":"message","role":"user","text":"Hi"}]}}')
		chat, why = o.chat("s1")
		self.assertEqual(("open nowhere; its last turn: done", "Last.", ""), (chat["state"], chat["said"], why))

	def test_orca_refusing_says_why(self):
		o = Orca("orca")
		o.run = mock.Mock(return_value=subprocess.CompletedProcess([], 1, '{"ok":false,"error":{"message":"Agent not found."}}', ""))
		self.assertEqual((None, "orca agent show: Agent not found."), o.chat("s1"))


if __name__ == "__main__":
	unittest.main()
