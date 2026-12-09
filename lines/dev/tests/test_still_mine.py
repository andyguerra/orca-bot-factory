"""still-mine (the Review and QA stations' stale-run guard) and verdict.sh's stage guard, over the GitHub fake.
Ported from the old still-mine-test.sh; each test names its check."""
from __future__ import annotations

import contextlib
import io
import os
import subprocess
import unittest

from factory import host
from factory.errors import Die, Usage
from fakegithub import Rig
from line import still_mine


class StillMineTest(unittest.TestCase):
	@classmethod
	def setUpClass(cls):
		cls.rig = Rig()

	@classmethod
	def tearDownClass(cls):
		cls.rig.close()

	def setUp(self):
		self.rig.reset()
		self.gh = self.rig.gh

	def run_cmd(self, *args: str):
		"""(exit code or the Die it raised, stdout, stderr)"""
		out, err = io.StringIO(), io.StringIO()
		with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
			try:
				rc = still_mine.run(self.rig.ctx, self.rig.tracker, self.rig.forge, list(args))
			except Die as e:
				rc = e
		return rc, out.getvalue(), err.getvalue()

	def stale_lines(self):
		return [r for r in self.rig.runs() if r["result"] == "stale"]

	def test_K1_still_in_review_exits_0(self):
		"""K1 still in review: exits 0"""
		self.gh.add_pr(number=7, labels=["factory:review", "size:S"])
		self.assertEqual(0, self.run_cmd("7", "review", "review")[0])

	def test_K1_silent(self):
		"""K1 silent"""
		self.gh.add_pr(number=7, labels=["factory:review", "size:S"])
		rc, out, err = self.run_cmd("7", "review", "review")
		self.assertEqual(("", ""), (out, err))

	def test_K1_no_log(self):
		"""K1 no log"""
		self.gh.add_pr(number=7, labels=["factory:review", "size:S"])
		self.run_cmd("7", "review", "review")
		self.assertEqual([], self.rig.runs())

	def test_K2_moved_to_qa_exits_1(self):
		"""K2 moved to qa: exits 1"""
		self.gh.add_pr(number=7, labels=["factory:qa", "size:S"])
		rc = self.run_cmd("7", "review", "review")[0]
		self.assertIsInstance(rc, Die)  # cli.main turns a Die into exit 1

	def test_K2_logs_stale_before_a_heavy_step(self):
		"""K2 logs stale before a heavy step"""
		self.gh.add_pr(number=7, labels=["factory:qa", "size:S"])
		self.run_cmd("7", "review", "review")
		(line,) = self.stale_lines()
		self.assertEqual(("review", "pr#7"), (line["station"], line["ref"]))
		self.assertIn("before a heavy step", line["note"])

	def test_K2_prints_why(self):
		"""K2 prints why"""
		self.gh.add_pr(number=7, labels=["factory:qa", "size:S"])
		rc = self.run_cmd("7", "review", "review")[0]
		self.assertIn("no longer review", str(rc))

	def test_K4_no_stage_exits_1(self):
		"""K4 no stage: exits 1"""
		self.gh.add_pr(number=7, labels=["size:S"])
		self.assertIsInstance(self.run_cmd("7", "qa", "qa")[0], Die)

	def test_K4_reason_no_stage(self):
		"""K4 reason no stage"""
		self.gh.add_pr(number=7, labels=["size:S"])
		self.assertIn("no stage", str(self.run_cmd("7", "qa", "qa")[0]))

	def test_K5_gh_fails_exits_2(self):
		"""K5 gh fails: exits 2"""
		self.gh.add_pr(number=7, labels=["factory:review"])
		self.gh.signed_out = True
		self.assertEqual(2, self.run_cmd("7", "review", "review")[0])

	def test_K5_reports_could_not_read_the_stage(self):
		"""K5 reports could not read the stage"""
		self.gh.add_pr(number=7, labels=["factory:review"])
		self.gh.signed_out = True
		self.assertIn("could not read the stage", self.run_cmd("7", "review", "review")[2])

	def test_K5_no_log(self):
		"""K5 no log"""
		self.gh.add_pr(number=7, labels=["factory:review"])
		self.gh.signed_out = True
		self.run_cmd("7", "review", "review")
		self.assertEqual([], self.rig.runs())

	def test_a_missing_pr_is_unreadable_not_stale(self):
		self.assertEqual(2, self.run_cmd("99", "review", "review")[0])
		self.assertEqual([], self.rig.runs())

	def test_a_wrong_command_line_is_a_usage_error(self):
		for args in ([], ["7", "review"], ["7", "review", "review", "x"]):
			with self.assertRaises(Usage):
				still_mine.run(self.rig.ctx, self.rig.tracker, self.rig.forge, args)


FAKE_GH = """#!/usr/bin/env bash
# The one call verdict.sh's stage guard makes (pr_stages): the PR's stages, comma separated.
case "$*" in
*issues/7/labels*) grep '^factory:' "$LABELS" | sed 's/^factory://' | paste -sd, - ;;
*) echo "fake gh: unknown '$*'" >&2; exit 1 ;;
esac
"""


class VerdictGuardTest(unittest.TestCase):
	"""verdict.sh is still a bash script; it refuses a verdict once the PR left the station's stage. One real run, three checks."""

	@classmethod
	def setUpClass(cls):
		cls.rig = Rig()
		verdict = cls.rig.repo.factory / "bin" / "verdict.sh"
		if not verdict.is_file():
			cls.rig.close()
			raise unittest.SkipTest("verdict.sh is part of the line")
		fake = cls.rig.repo.tmp / "fakebin"
		fake.mkdir()
		(fake / "gh").write_text(FAKE_GH, encoding="utf-8", newline="\n")
		labels = cls.rig.repo.tmp / "labels"
		labels.write_text("factory:qa\n", encoding="utf-8", newline="\n")
		env = {**os.environ, "PATH": f"{fake}{os.pathsep}{os.environ['PATH']}", "LABELS": labels.as_posix()}
		cls.result = subprocess.run([host.find_bash(), verdict.as_posix(), "7", "review", "pass"], env=env, capture_output=True,
			text=True, encoding="utf-8", errors="replace")

	@classmethod
	def tearDownClass(cls):
		cls.rig.close()

	def test_K3_verdict_refuses(self):
		"""K3 verdict refuses"""
		self.assertEqual(1, self.result.returncode, self.result.stderr)

	def test_K3_message(self):
		"""K3 message"""
		self.assertIn("PR #7 is at 'qa', no longer review: another run already finished it. No verdict written; stopping this run.",
			self.result.stderr)

	def test_K3_stale_log(self):
		"""K3 stale log"""
		(stale,) = [x for x in self.rig.runs() if x["result"] == "stale"]
		self.assertEqual("PR is at 'qa', no longer review", stale["note"])


class ItemOfPrTest(unittest.TestCase):
	"""item_of_pr (lib-line.sh), which verdict.sh and ship.sh use until they are ported: the same rule as ports.item_in."""

	@classmethod
	def setUpClass(cls):
		cls.rig = Rig()
		cls.fake = cls.rig.repo.tmp / "fakebin"
		cls.fake.mkdir()
		(cls.fake / "gh").write_text('#!/usr/bin/env bash\nprintf \'%s\\n\' "$BODY"\n', encoding="utf-8", newline="\n")

	@classmethod
	def tearDownClass(cls):
		cls.rig.close()

	def item(self, body: str) -> str:
		env = {**os.environ, "PATH": f"{self.fake}{os.pathsep}{os.environ['PATH']}", "BODY": body}
		lib = (self.rig.repo.factory / "bin" / "lib.sh").as_posix()
		r = subprocess.run([host.find_bash(), "-c", f'. "{lib}" && item_of_pr 7'], env=env, capture_output=True, text=True,
			encoding="utf-8", errors="replace")
		self.assertEqual(0, r.returncode, r.stderr)
		return r.stdout

	def test_the_mark_wins_then_the_first_closes_then_nothing(self):
		self.assertEqual("12", self.item("Closes #7\n<!-- factory:item=12 -->"))
		self.assertEqual("8", self.item("see\nfixes #8 and closes #9"))
		self.assertEqual("10", self.item("RESOLVES #10"))
		self.assertEqual("", self.item("mentions #12 only"))


if __name__ == "__main__":
	unittest.main()
