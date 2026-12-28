"""The check of the job model (model/check.py) tells a real result from a false one, and the command that installs its TLC
(setup_tlc.py) installs only the pinned one. Needs no Java. Run by verify.sh."""
import contextlib
import io
import os
import re
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE / "model")]
import check
import setup_tlc

PASSES = "Model checking completed. No error has been found.\n"
BREAKS = "Error: Invariant OneWorker is violated.\nState 2: <PcSleeps line 1, col 1 to line 2, col 2 of module Jobs>\n"
CRASHES = "Error: Parsing or semantic analysis failed.\n"


class Judges(unittest.TestCase):
	holds = check.Setting("x", "review", frozenset(), frozenset(), ("OneWorker",))
	fails = replace(holds, fails=True, step="PcSleeps")

	def test_a_promise_that_should_hold(self):
		self.assertEqual("", check.wrong(self.holds, PASSES))
		self.assertIn("OneWorker is broken", check.wrong(self.holds, BREAKS))
		self.assertIn("without an answer", check.wrong(self.holds, CRASHES))

	def test_a_promise_that_should_break_must_break_itself_and_through_its_step(self):
		self.assertEqual("", check.wrong(self.fails, BREAKS))
		self.assertIn("everything holds", check.wrong(self.fails, PASSES))
		self.assertIn("without an answer", check.wrong(self.fails, CRASHES))
		self.assertIn("OneWorker is", check.wrong(replace(self.fails, promises=("OneResult",)), BREAKS))
		self.assertIn("not through RunAsks", check.wrong(replace(self.fails, step="RunAsks"), BREAKS))

	def test_tlc_names_no_temporal_promise(self):
		self.assertEqual("DeadIsPickedUp", check.broken("Error: Temporal properties were violated.\n"))


class Settings(unittest.TestCase):
	"""TLC says nothing about a name it does not know: a rule or mishap misspelt here would just never apply."""
	model = check.MODEL.read_text(encoding="utf-8")

	def test_the_names_are_the_model_s(self):
		rules = {r for s in check.settings() for r in s.rules}
		mishaps = {m for s in check.settings() for m in s.mishaps}
		self.assertEqual(set(re.findall(r'On\("([\w-]+)"\)', self.model)), rules)
		self.assertEqual(set(re.findall(r'(?:May|Allowed)\("([\w-]+)"\)', self.model)), mishaps)
		for step in filter(None, (s.step for s in check.settings())):
			self.assertRegex(self.model, rf"(?m)^{step}\b.*==")

	def test_every_rule_has_a_setting_that_breaks_without_it(self):
		for kind in ("review", "build"):
			new = check.TODAY[kind] | check.NEW[kind]
			missed = {r for s in check.settings() if s.kind == kind and s.fails and "without" in s.name for r in new - s.rules}
			self.assertEqual(new, missed)

	def test_a_known_problem_shows_also_after_its_fix(self):
		def known() -> list[check.Setting]:
			return [s for s in check.settings() if "-known-" in s.name]
		before = known()
		self.assertEqual(6, len(before))
		with mock.patch.object(check, "TODAY", {kind: check.TODAY[kind] | check.NEW[kind] for kind in check.NEW}):
			self.assertEqual(before, known())


class Main(unittest.TestCase):
	def main(self, java, ci, installed=True) -> tuple[int, str]:
		out = io.StringIO()
		with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(out), mock.patch.dict(os.environ, {"CI": ci}), \
				mock.patch.object(check, "java", return_value=java), mock.patch.object(check, "check", return_value=0), \
				mock.patch.object(setup_tlc, "path", return_value=check.MODEL if installed else Path(tmp) / "none.jar"):
			return check.main([]), out.getvalue()

	def test_without_java_it_is_skipped_here_and_fails_on_github(self):
		self.assertEqual((0, "skip job model: no Java 11 or newer\n"), self.main(None, ci=""))
		self.assertEqual((1, "FAIL job model: no Java 11 or newer\n"), self.main(None, ci="true"))

	def test_java_without_tlc_fails_and_names_the_command(self):
		rc, out = self.main("java", ci="", installed=False)
		self.assertEqual(1, rc)
		self.assertIn(setup_tlc.SETUP, out)

	def test_java_home_may_name_a_folder_that_is_gone_or_an_old_java(self):
		def run(cmd, **_):
			if cmd[0] == "java":
				return subprocess.CompletedProcess(cmd, 0, "", 'openjdk version "17.0.12" 2024-07-16')
			if "gone" in cmd[0]:
				raise FileNotFoundError(cmd[0])
			return subprocess.CompletedProcess(cmd, 0, "", 'java version "1.8.0_401"')
		for home in ("/gone", "/old"):
			with self.subTest(home), mock.patch.dict(os.environ, {"JAVA_HOME": home}), mock.patch.object(subprocess, "run", run):
				self.assertEqual("java", check.java())


class SetupTlc(unittest.TestCase):
	def test_another_file_than_the_pinned_one_is_not_installed(self):
		with tempfile.TemporaryDirectory() as tmp:
			target = Path(tmp) / "tlc" / "tla2tools.jar"
			with mock.patch.object(setup_tlc, "path", return_value=target), mock.patch.object(setup_tlc, "download", return_value=b"other"):
				with self.assertRaisesRegex(SystemExit, "SHA-256"):
					setup_tlc.install(Path(tmp))
			self.assertFalse(target.parent.exists())


if __name__ == "__main__":
	unittest.main()
