"""The rules a pull request is judged by are the main branch's, never its own copy (#265): `factory verdict` and `factory gate`
run as a bot runs them, over a real origin, with GitHub faked."""
from __future__ import annotations

import contextlib
import io
import re
import unittest
from pathlib import Path
from unittest import mock

import line
from factory import config
from factory.errors import Die
from line import gate, protected
from linerig import BuilderRig

ROUNDS = "FACTORY_MAX_ROUNDS"


class RulesCase(unittest.TestCase):
	def setUp(self):
		self.rig = BuilderRig()
		self.addCleanup(self.rig.close)
		self.enterContext(mock.patch.object(line, "FACTORY_DIR", self.rig.repo.factory))
		self.enterContext(mock.patch("line.trackers.load", return_value=(self.rig.tracker, self.rig.forge)))

	def on_main(self, path: str, text: str) -> None:
		"""Commit a file to origin's main; this clone learns of it only by a fetch."""
		self.rig.git("checkout", "-q", "-f", "main")
		self.rig.commit(path, text)
		self.rig.git("push", "-q", "origin", "main")
		self.rig.git("update-ref", "refs/remotes/origin/main", "main~1")

	def branch(self, path: str, text: str) -> None:
		self.rig.fresh_branch("factory/12-work")
		self.rig.commit(path, text)

	def file(self, path: str) -> str:
		return (self.rig.root / path).read_text(encoding="utf-8")

	def run_it(self, *args: str, cwd: Path | None = None) -> tuple[int, str]:
		out = io.StringIO()
		with contextlib.chdir(cwd or self.rig.root), contextlib.redirect_stdout(out):
			try:
				rc = line.COMMANDS[args[0]](list(args[1:]))
			except Die as e:
				return 1, out.getvalue() + str(e)
		return rc, out.getvalue()


class VerdictTest(RulesCase):
	def sent_back_twice(self) -> str:
		"""What `verdict` says of a second send-back, which main's limit of 1 does not allow."""
		gh = self.rig.gh
		gh.add_issue(number=12, labels=["factory:building", "builder:sonnet"])
		gh.add_pr(number=7, labels=["factory:review"], body="Closes #12", branch="factory/12-work")
		sha = gh.items[7]["head_sha"]
		gh.add_comment(7, f"<!-- factory:review:changes sha={'a' * 40} -->\n### review · changes\n\nreport")
		report = self.rig.repo.tmp / "report.md"
		report.write_text("Bad.\n\nNeeds: a correctness review → by hand\n", encoding="utf-8")
		return self.run_it("verdict", "7", "review", "changes", str(report), sha)[1]

	def test_a_pull_request_that_raises_the_limit_in_the_project_s_file(self):
		self.on_main("factory/config.sh", self.file("factory/config.sh") + f"{ROUNDS}=9\n")  # left over: .factory/ has taken its place
		self.on_main(".factory/config.sh", f"{ROUNDS}=1\n")
		self.branch(".factory/config.sh", f"{ROUNDS}=9\n")
		self.assertIn("VERDICT=stuck ROUNDS=2", self.sent_back_twice())

	def test_a_pull_request_that_raises_the_limit_in_the_program_s_list(self):
		self.on_main("factory/config.sh", "\n".join(x for x in self.file("factory/config.sh").splitlines() if ROUNDS not in x) + "\n")
		path = "factory/defaults/config.sh"
		self.branch(path, self.file(path).replace(f"{ROUNDS}=1", f"{ROUNDS}=9"))
		self.assertIn(f"{ROUNDS}=9", self.file(path))
		self.assertIn("VERDICT=stuck ROUNDS=2", self.sent_back_twice())

	def test_a_pull_request_that_raises_the_limit_in_the_old_file(self):
		self.branch("factory/config.sh", self.file("factory/config.sh") + f"{ROUNDS}=9\n")
		self.assertIn("VERDICT=stuck ROUNDS=2", self.sent_back_twice())

	def test_a_limit_just_merged_counts_although_this_clone_has_not_fetched_it(self):
		self.on_main("factory/config.sh", self.file("factory/config.sh") + f"{ROUNDS}=2\n")
		self.rig.git("checkout", "-q", "-B", "factory/12-work", "main~1")
		self.assertIn("VERDICT=changes ROUNDS=2", self.sent_back_twice())

	def test_a_limit_in_the_PCs_file_does_not_count(self):
		self.branch("work.txt", "work\n")
		self.rig.repo.append_pc(f"{ROUNDS}=9\n")
		self.assertIn("VERDICT=stuck ROUNDS=2", self.sent_back_twice())

	def test_every_file_that_can_change_the_protected_list_is_on_it_in_a_new_install(self):
		paths = self.rig.ctx.cfg.get("FACTORY_PROTECTED_PATHS").split()
		for file in (config.LIST, *(f"factory/{name}" for name in config.PROJECT_FILES), *(config.MOVED + name for name in config.PROJECT_FILES)):
			with self.subTest(file):
				self.assertTrue(any(protected._covers(p, file) for p in paths))

	def test_a_pull_request_that_takes_a_file_off_the_protected_list(self):
		self.on_main("factory/config.sh", self.file("factory/config.sh") + 'FACTORY_PROTECTED_PATHS="factory/config.sh"\n')
		self.branch("factory/config.sh", self.file("factory/config.sh") + 'FACTORY_PROTECTED_PATHS=""\n')
		self.assert_waits_for_the_owner()

	def test_a_protected_list_in_the_PCs_file_does_not_count(self):
		self.on_main("factory/config.sh", self.file("factory/config.sh") + 'FACTORY_PROTECTED_PATHS="factory/config.sh"\n')
		self.branch("factory/config.sh", self.file("factory/config.sh") + "# work\n")
		self.rig.repo.append_pc('FACTORY_PROTECTED_PATHS=""\n')
		self.assert_waits_for_the_owner()

	def assert_waits_for_the_owner(self) -> None:
		"""QA's pass, the last one, on a pull request that changes factory/config.sh."""
		gh = self.rig.gh
		gh.add_issue(number=12, labels=["factory:qa"])
		gh.add_pr(number=7, labels=["factory:qa"], body="Closes #12", branch="factory/12-work", files=["factory/config.sh"])
		report = self.rig.repo.tmp / "report.md"
		report.write_text("Good.\n\nNeeds: real use → by hand\n", encoding="utf-8")
		self.assertIn("VERDICT=pass", self.run_it("verdict", "7", "qa", "pass", str(report), gh.items[7]["head_sha"])[1])
		self.assertEqual({"factory:needs-human"}, gh.labels(7))


class NoNetworkTest(RulesCase):
	def test_what_judges_a_pull_request_stops_with_the_reason(self):
		self.branch("work.txt", "work\n")
		self.rig.git("remote", "set-url", "origin", (self.rig.repo.tmp / "gone.git").as_posix())
		before = len(self.rig.gh.calls)
		for args in (("gate",), ("open-pr", "12"), ("verdict", "7", "review", "pass"), ("ship",)):
			with self.subTest(args[0]):
				rc, said = self.run_it(*args)
				self.assertEqual(1, rc)
				self.assertRegex(said, r"\Acould not fetch origin/main, where the project's rules are: git fetch failed")
				self.assertIn("gone.git", said)
		self.assertEqual(before, len(self.rig.gh.calls))


class GateTest(RulesCase):
	def gate(self, scan: tuple[int, list[str]] = (0, []), cwd: Path | None = None) -> tuple[int, str]:
		with mock.patch.object(gate, "scan_secrets", return_value=scan):
			return self.run_it("gate", cwd=cwd)

	def refused(self, cwd: Path | None = None) -> str:
		rc, out = self.gate(cwd=cwd)
		self.assertEqual(1, rc)
		self.assertIn("GATE=fail:settings LOG=", out)
		self.assertEqual("failure", self.rig.gh.statuses[self.rig.git("rev-parse", "factory/12-work").strip()][-1]["state"])
		return out

	def test_a_branch_whose_project_file_is_broken_is_refused_with_the_line(self):
		self.branch(".factory/config.sh", f'FACTORY_APP="x"\n{ROUNDS}=two\nFACTORY_OOPS=1\n')
		out = self.refused()
		self.assertIn(f".factory/config.sh:2: {ROUNDS} must be a number", out)
		self.assertIn(".factory/config.sh:3: FACTORY_OOPS is not a setting", out)

	def test_a_branch_with_a_line_that_would_not_count_is_refused_with_the_reason(self):
		self.rig.fresh_branch("factory/12-work")
		self.rig.write(".factory/config.sh", 'FACTORY_APP="x"\nFACTORY_TZ="UTC"\nFACTORY_REPO="acme/app"\n')
		self.rig.commit(".factory/project.env", "FACTORY_LINE=dev\n")
		out = self.refused()
		for where, why in ((".factory/config.sh:2: FACTORY_TZ", "it belongs on the PC"), (".factory/config.sh:3: FACTORY_REPO", "it belongs on the PC"),
				(".factory/project.env:1: FACTORY_LINE", "only the program sets it")):
			self.assertIn(f"{where} does not count here: {why}; remove the line\n", out)
		self.assertNotIn("FACTORY_APP", out)

	def test_a_branch_whose_list_makes_a_line_of_main_stop_counting_is_refused(self):
		self.on_main(".factory/config.sh", "FACTORY_QA_BATCH_SIZE=7\n")
		self.rig.git("fetch", "-q", "origin")
		path = "factory/defaults/config.sh"
		text = self.file(path)
		self.branch(path, re.sub(r"(?m)^(FACTORY_QA_BATCH_SIZE=.*)\[project number\]", r"\1[program number]", text))
		self.assertNotEqual(text, self.file(path))
		self.assertEqual([path], self.rig.git("diff", "--name-only", "origin/main", "HEAD").split())
		self.assertIn(".factory/config.sh:1: FACTORY_QA_BATCH_SIZE does not count here: only the program sets it; remove the line\n", self.refused())

	def test_a_branch_with_a_role_note_that_cannot_be_read_is_refused(self):
		self.branch(".factory/roles/qa.md", "fine\n")
		(self.rig.root / ".factory" / "roles" / "medic.md").write_bytes(b"caf\xe9\n")
		self.rig.git("add", "-A")
		self.rig.git("commit", "-qm", "a note in Latin-1")
		self.assertIn(".factory/roles/medic.md: cannot be read", self.refused())

	def test_a_branch_whose_old_file_is_broken_is_refused_too(self):
		self.branch("factory/config.sh", self.file("factory/config.sh") + "oops\nFACTORY_RETIRED=1\n")
		out = self.refused()
		self.assertRegex(out, r"factory/config\.sh:\d+: not KEY=value: oops")
		self.assertNotIn("FACTORY_RETIRED", out)

	def test_a_branch_whose_list_is_broken_is_refused_with_the_line(self):
		path = "factory/defaults/config.sh"
		self.branch(path, f"FACTORY_NEW=1  # no mark\n{self.file(path)}")
		self.rig.git("checkout", "-q", "main")  # the command runs from here: the branch's own copy stops at the line by itself
		wt = self.rig.repo.tmp / "wt"
		self.rig.git("worktree", "add", "-q", str(wt), "factory/12-work")
		out = self.refused(wt)
		self.assertIn("factory/defaults/config.sh:1: FACTORY_NEW has no [home kind]", out)

	def test_a_line_is_not_quoted_before_the_scan_has_passed_it(self):
		self.branch(".factory/config.sh", "a-key-on-a-broken-line\n")
		self.assertNotIn("a-key-on-a-broken-line", self.gate((1, ["secret found"]))[1])

	def test_a_branch_that_adds_a_setting_and_uses_it_passes(self):
		path = "factory/defaults/config.sh"
		self.rig.fresh_branch("factory/12-work")
		self.rig.write(".factory/config.sh", "FACTORY_NEW=2\n")
		self.rig.commit(path, f"{self.file(path)}FACTORY_NEW=1  # [project number] new\n")
		self.assertIn("GATE=pass", self.gate()[1])


if __name__ == "__main__":
	unittest.main()
