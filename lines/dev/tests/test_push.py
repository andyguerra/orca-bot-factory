"""push: scan the commits of the checked-out branch and push them, with no verify.sh and no status (GHSA-3prw-mgmj-c3h5). Over a
real checkout with an origin, and the real `factory cleanup` that follows it in RUN.md step 5. And the texts a run reads: they
name no other way to push."""
from __future__ import annotations

import contextlib
import io
import re
import unittest
from unittest import mock

from factory import cleanup
from factory.cli import FACTORY_DIR
from factory.errors import Die, Usage
from fakes import FakeOrca
from line import gate, gitleaks, push, worktree
from linerig import BuilderRig
from test_gate import REAL_KEY, fake_gitleaks, real_gitleaks

BRANCH = "factory/7-add-thing"
KEY_LINE = f'aws_key = "{REAL_KEY}"\n'


class PushCase(unittest.TestCase):
	"""One run's workspace: a bot-* worktree of the rig's repo on the issue's branch."""

	@classmethod
	def setUpClass(cls):
		cls.rig = BuilderRig(verify='echo ran > "$(git rev-parse --git-common-dir)/verify-ran"')
		cls.addClassCleanup(cls.rig.close)

	def setUp(self):
		self.rig.reset()
		self.rig.quietly("push", "-q", "origin", "--delete", BRANCH)
		self.ws = self.rig.repo.tmp / "bot-builder-opus-1"
		self.rig.git("worktree", "add", "-q", "-B", BRANCH, str(self.ws), "main")
		self.addCleanup(self.rig.quietly, "worktree", "remove", "--force", str(self.ws))
		self.use_gitleaks(fake_gitleaks(self.rig.repo.tmp / "fakebin", 0))

	def use_gitleaks(self, binary: str | None) -> None:
		patch = mock.patch.object(gitleaks, "find", return_value=binary)
		patch.start()
		self.addCleanup(patch.stop)

	def commit(self, path: str = "work.txt", text: str = "work\n") -> str:
		(self.ws / path).write_text(text, encoding="utf-8", newline="\n")
		self.rig.repo.git("add", "-A", cwd=self.ws)
		self.rig.repo.git("commit", "-q", "-m", path, cwd=self.ws)
		return worktree.head(self.ws)

	def push(self) -> tuple[int, str]:
		out = io.StringIO()
		with mock.patch.object(worktree, "top", return_value=self.ws), contextlib.redirect_stdout(out):
			rc = push.run(self.rig.ctx, [])
		return rc, out.getvalue()

	def clean_up(self) -> None:
		with contextlib.redirect_stdout(io.StringIO()):
			cleanup.run(self.rig.ctx, [str(self.ws)], main=self.rig.root, here=self.rig.repo.tmp, orca=FakeOrca())

	def on_origin(self) -> dict[str, str]:
		rows = (line.split("\t") for line in self.rig.git("ls-remote", "--heads", "origin").splitlines())
		return {ref.removeprefix("refs/heads/"): sha for sha, ref in rows}

	def assert_nothing_to_push(self, more: str = "") -> None:
		before = self.on_origin()
		self.assertEqual((0, f"nothing to push: {worktree.head(self.ws)[:12]} is already on a remote branch{more}\n"), self.push())
		self.assertEqual(before, self.on_origin())

	def assert_refused(self, why: str) -> None:
		before = self.on_origin()
		with self.assertRaises(Die) as caught:
			self.push()
		self.assertIn(why, str(caught.exception))
		self.assertEqual(before, self.on_origin())


class UnfinishedWorkTest(PushCase):
	def test_unfinished_work_is_on_origin_and_the_workspace_goes(self):
		self.use_gitleaks(real_gitleaks())
		sha = self.commit()
		self.assertEqual((0, f"PUSHED {sha[:12]} to origin/{BRANCH}\n"), self.push())
		self.assertEqual(sha, self.on_origin()[BRANCH])
		self.clean_up()
		self.assertFalse(self.ws.exists())

	def test_a_new_file_left_beside_the_commits_holds_back_only_the_workspace(self):
		sha = self.commit()
		(self.ws / "new.txt").write_text("new\n", encoding="utf-8")
		self.assertEqual(0, self.push()[0])
		self.assertEqual(sha, self.on_origin()[BRANCH])
		self.clean_up()
		self.assertTrue((self.ws / "new.txt").exists())

	def test_it_runs_no_verify_and_writes_no_status_and_no_pass(self):
		self.commit()
		self.assertEqual(0, self.push()[0])
		self.assertFalse((self.rig.root / ".git" / "verify-ran").exists())
		self.assertEqual({}, dict(self.rig.gh.statuses))
		self.assertEqual([], self.rig.runs())

	def test_a_branch_with_no_commits_of_its_own_is_not_made_on_origin(self):
		self.assert_nothing_to_push()
		self.assertNotIn(BRANCH, self.on_origin())

	def test_work_already_on_origin_needs_no_branch(self):
		self.commit()
		self.assertEqual(0, self.push()[0])
		self.rig.repo.git("checkout", "-q", "--detach", cwd=self.ws)
		self.assert_nothing_to_push()
		self.clean_up()
		self.assertFalse(self.ws.exists())

	def test_an_uncommitted_change_on_work_already_on_origin_stays_in_its_workspace(self):
		self.commit()
		self.assertEqual(0, self.push()[0])
		for name in ("work.txt", "new.txt"):
			with self.subTest(name):
				(self.ws / name).write_text("more\n", encoding="utf-8")
				self.assert_nothing_to_push("; the changes that are not committed stay in this workspace")
				self.rig.repo.git("checkout", "-q", "work.txt", cwd=self.ws)
		self.clean_up()
		self.assertTrue(self.ws.exists())

	def test_the_base_branch_as_it_is_on_origin(self):
		self.rig.repo.git("checkout", "-q", "--ignore-other-worktrees", "main", cwd=self.ws)
		self.assert_nothing_to_push()

	def test_a_tag_named_like_the_branch_makes_no_new_branch(self):
		"""#278: git's short name for the branch is then `heads/<name>`."""
		sha = self.commit()
		self.rig.git("tag", BRANCH, "main")
		self.addCleanup(self.rig.git, "tag", "-d", BRANCH)
		self.assertEqual((0, f"PUSHED {sha[:12]} to origin/{BRANCH}\n"), self.push())
		self.assertEqual(sha, self.on_origin()[BRANCH])
		self.assertNotIn(f"heads/{BRANCH}", self.on_origin())

	def test_it_reads_the_commits_as_they_are_stored(self):
		sha = self.commit()
		main = self.rig.git("rev-parse", "origin/main").strip()
		self.rig.git("replace", "--graft", main, sha)
		self.addCleanup(self.rig.git, "replace", "-d", main)
		self.assertEqual((0, f"PUSHED {sha[:12]} to origin/{BRANCH}\n"), self.push())
		self.assertEqual(sha, self.on_origin()[BRANCH])


class StoppedByTheScanTest(PushCase):
	def test_a_branch_the_gate_refused_stays_in_its_workspace(self):
		self.use_gitleaks(real_gitleaks())
		self.commit("d.txt", KEY_LINE)
		with contextlib.redirect_stdout(io.StringIO()) as gate_out:
			self.assertEqual(1, gate.gate(self.rig.ctx, self.rig.forge, self.ws))
		rc, out = self.push()
		self.assertEqual(1, rc)
		for said in (gate_out.getvalue(), out):
			self.assertIn("GATE=fail:secret (not pushed) LOG=", said)
			self.assertNotIn(REAL_KEY, said)
		self.assertNotIn(BRANCH, self.on_origin())
		self.clean_up()
		self.assertTrue((self.ws / "d.txt").exists())

	def test_the_run_log_does_not_call_it_a_failed_gate(self):
		"""#278: `factory where` shows a commit's last `gate` row."""
		self.commit()
		self.use_gitleaks(None)
		self.assertEqual(1, self.push()[0])
		self.assertEqual([("push", "fail:scanner")], [(r["station"], r["result"]) for r in self.rig.runs()])

	def test_a_later_commit_does_not_move_a_branch_already_on_origin(self):
		self.use_gitleaks(real_gitleaks())
		first = self.commit()
		self.assertEqual(0, self.push()[0])
		self.commit("d.txt", KEY_LINE)
		self.assertEqual(1, self.push()[0])
		self.assertEqual(first, self.on_origin()[BRANCH])
		self.clean_up()
		self.assertTrue(self.ws.exists())

	def test_the_command_exits_1_when_the_scan_cannot_run(self):
		self.commit()
		done = self.rig.repo.run_factory("push", cwd=self.ws)
		self.assertEqual(1, done.returncode, done.stderr.decode("utf-8", "replace"))
		self.assertIn(b"GATE=fail:scanner (not pushed) LOG=", done.stdout)
		self.assertNotIn(BRANCH, self.on_origin())


class RefusedTest(PushCase):
	def test_the_base_branch(self):
		self.rig.repo.git("checkout", "-q", "--ignore-other-worktrees", "main", cwd=self.ws)
		self.rig.repo.git("commit", "-q", "--allow-empty", "-m", "on main", cwd=self.ws)
		self.addCleanup(self.rig.git, "reset", "-q", "--hard", "origin/main")
		self.assert_refused("not on a work branch (main): nothing pushed")

	def test_a_checkout_without_a_branch(self):
		self.rig.repo.git("checkout", "-q", "--detach", cwd=self.ws)
		self.commit()
		self.assert_refused("not on a work branch (HEAD): nothing pushed")

	def test_an_uncommitted_change(self):
		self.commit()
		(self.ws / "work.txt").write_text("more\n", encoding="utf-8")
		self.assert_refused("uncommitted changes: nothing pushed")

	def test_an_argument(self):
		with self.assertRaises(Usage):
			push.run(self.rig.ctx, ["origin"])


THE_RULE = "A work branch is pushed only by the `factory` commands, never with `git push`."


class RunTextsTest(unittest.TestCase):
	"""A sentence about pushing in a text a run reads names the `factory` command that does it, or is one of these."""
	NO_INSTRUCTION = {
		"RUN.md": ["When it refuses, push in no other way:", "keeps one that is not pushed,", "only when it is clean and pushed;"],
		"PLAYBOOK.md": ["**on-goal** (pushes the goal directly)", "It scans the branch as the gate does before it pushes;",
			"Never merge, push or edit files.", "commits pushed straight to main without a PR.", "nothing was pushed or changed."],
		"roles/medic.md": ["with no push or rebase inside the step;"],
	}

	def test_no_text_names_another_way_to_push(self):
		texts = [FACTORY_DIR / name for name in ("RUN.md", "RUN-line.md", "PLAYBOOK.md")] + sorted((FACTORY_DIR / "roles").glob("*.md"))
		for path in texts:
			name = path.relative_to(FACTORY_DIR).as_posix()
			for sentence in re.split(r"(?<=[.:;])\s+", path.read_text(encoding="utf-8").replace(THE_RULE, "")):
				rest = sentence
				for known in self.NO_INSTRUCTION.get(name, []):
					rest = rest.replace(known, "")
				if not re.search(r"\bpush\w*", rest, re.I):
					continue
				with self.subTest(name, sentence=sentence):
					self.assertRegex(sentence, r"factory (push|gate|escalate)\b")
					self.assertNotRegex(sentence, r"\bgit\b[^`]*\bpush")

	def test_every_station_reads_the_rule(self):
		self.assertIn(THE_RULE, (FACTORY_DIR / "RUN.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
	unittest.main()
