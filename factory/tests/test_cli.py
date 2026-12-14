"""factory <command>: the engine's commands first, then the installed line's (its `line` package), then usage."""
from __future__ import annotations

import contextlib
import io
import types
import unittest
from unittest import mock

from factory import cli


class LineCommandsTest(unittest.TestCase):
	def main(self, argv, line):
		err = io.StringIO()
		with mock.patch.object(cli, "_line", return_value=line), contextlib.redirect_stderr(err):
			return cli.main(argv), err.getvalue()

	def line(self, **commands):
		return types.SimpleNamespace(COMMANDS=commands, USAGE="line usage text")

	def test_a_command_the_engine_lacks_is_looked_up_in_the_line(self):
		self.assertEqual((7, ""), self.main(["ship-it", "a", "b"], self.line(**{"ship-it": lambda args: 7 if args == ["a", "b"] else 0})))

	def test_an_engine_command_wins(self):
		line = self.line(lease=lambda args: 7)
		rc, _ = self.main(["lease"], line)
		self.assertEqual(2, rc)  # the engine's own lease: a usage error, not the line's 7

	def test_an_unknown_command_prints_the_engine_and_the_line_usage(self):
		rc, err = self.main(["nope"], self.line())
		self.assertEqual(2, rc)
		self.assertIn("usage: factory <command>", err)
		self.assertIn("line usage text", err)

	def test_no_arguments_print_the_usage_too(self):
		rc, err = self.main([], self.line())
		self.assertEqual((2, True), (rc, "line usage text" in err))

	def test_an_engine_without_a_line_still_prints_its_usage(self):
		rc, err = self.main(["nope"], None)
		self.assertEqual((2, False), (rc, "line usage text" in err))
		self.assertIn("usage: factory <command>", err)

	def test_a_usage_error_and_a_refusal_of_a_line_command_keep_their_exit_codes(self):
		from factory.errors import Die, Usage

		def usage(args):
			raise Usage("x <a>")

		def die(args):
			raise Die("no")
		self.assertEqual(2, self.main(["x"], self.line(x=usage))[0])
		rc, err = self.main(["y"], self.line(y=die))
		self.assertEqual((1, "factory: no\n"), (rc, err))


class EngineCommandsTest(unittest.TestCase):
	def test_the_bookkeeping_commands_are_the_engines(self):
		"""has-improve, improver-mark, label and stage do not depend on a line being installed"""
		for name in ("has-improve", "improver-mark", "label", "stage"):
			self.assertIn(name, cli.COMMANDS)


class InstalledLineTest(unittest.TestCase):
	def test_the_dev_line_commands_are_found(self):
		line = cli._line()
		if line is None:
			self.skipTest("no line installed")
		self.assertTrue({"claim", "digest", "has-liaison", "has-medic", "has-qa-batch", "has-work", "liaison-feed", "liaison-post",
			"next-pr", "ship", "still-mine"} <= set(line.COMMANDS))
		for name in line.COMMANDS:
			self.assertIsNotNone(cli._find(name))
		self.assertIsNone(cli._find("definitely-not-a-command"))


if __name__ == "__main__":
	unittest.main()


class ReaderLeavesEarlyTest(unittest.TestCase):
	def test_a_reader_that_stops_after_the_first_line_is_not_an_error(self):
		"""`factory start review | head -1`: the worktree is made, the exit code is 0 and errors.log stays empty. On Windows
		the closed pipe surfaces as EINVAL, which used to fail the command after its work was done."""
		import subprocess
		from factorytest import TempRepo
		from factory import host
		with TempRepo() as r:
			r.publish()
			launcher = r.factory / "bin" / ("factory.cmd" if host.WINDOWS else "factory")
			p = subprocess.Popen([str(launcher), "start", "review"], cwd=r.tmp, env=r.fake_orca_env(), stdout=subprocess.PIPE,
				stderr=subprocess.PIPE)
			first = p.stdout.readline()
			p.stdout.close()
			err = p.stderr.read()
			p.wait(timeout=120)
			self.assertTrue(first.startswith(b"WORKTREE="), first)
			self.assertEqual(0, p.returncode, err)
			self.assertNotIn(b"failed", err)
			self.assertFalse((r.ctx().logs / "errors.log").is_file() and "start failed" in (r.ctx().logs / "errors.log").read_text())


class TestRunTest(unittest.TestCase):
	"""factory test names every failed test on its last line, so a caller keeping only the tail still knows which."""

	def test_the_last_line_names_each_failure_and_error(self):
		import tempfile
		from pathlib import Path
		with tempfile.TemporaryDirectory() as d:
			Path(d, "test_tailprobe.py").write_text(
				"import unittest\n"
				"class T(unittest.TestCase):\n"
				"\tdef test_ok(self): pass\n"
				"\tdef test_wrong(self): self.assertEqual(1, 2)\n"
				"\tdef test_broken(self): raise RuntimeError('x')\n", encoding="utf-8")
			out = io.StringIO()
			code = cli.run_tests(Path(d), "test_tailprobe.py", out)
		last = out.getvalue().rstrip("\n").splitlines()[-1]
		self.assertEqual(1, code)
		self.assertEqual("factory test: 2 failed: test_tailprobe.T.test_wrong, test_tailprobe.T.test_broken", last)

	def test_a_test_that_leaves_stdout_replaced_fails_the_run(self):
		import sys
		import tempfile
		from pathlib import Path
		with tempfile.TemporaryDirectory() as d:
			Path(d, "test_leak.py").write_text(
				"import io, sys, unittest\nclass T(unittest.TestCase):\n\tdef test_ok(self): sys.stdout = io.StringIO()\n",
				encoding="utf-8")
			out = io.StringIO()
			before = sys.stdout
			code = cli.run_tests(Path(d), "test_leak.py", out)
		self.assertIs(before, sys.stdout)
		self.assertEqual(1, code)
		self.assertEqual("factory test: 1 failed: a test left sys.stdout replaced", out.getvalue().rstrip("\n").splitlines()[-1])

	def test_a_green_run_adds_no_line(self):
		import tempfile
		from pathlib import Path
		with tempfile.TemporaryDirectory() as d:
			Path(d, "test_tailgreen.py").write_text(
				"import unittest\nclass T(unittest.TestCase):\n\tdef test_ok(self): pass\n", encoding="utf-8")
			out = io.StringIO()
			code = cli.run_tests(Path(d), "test_tailgreen.py", out)
		self.assertEqual(0, code)
		self.assertNotIn("factory test:", out.getvalue())
