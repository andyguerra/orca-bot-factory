"""`factory squeeze`: what reaches the bot for short and long output, with a fake in place of Haiku."""
from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

from factory import host, squeeze
from factory.errors import Die, Usage
from factorytest import TempRepo

LONG = "".join(f"line {n} é\n" for n in range(1, 1001))


class FakeHaiku:
	def __init__(self, answer="the short version", error: Exception | None = None):
		self.calls, self.answer, self.error = [], answer, error

	def __call__(self, text, need, model):
		self.calls.append((text, need, model))
		if self.error:
			raise self.error
		return self.answer


class SqueezeTest(unittest.TestCase):
	def setUp(self):
		repo = TempRepo()
		self.addCleanup(repo.close)
		self.repo, self.ctx = repo, repo.ctx()
		self.folder = self.ctx.state_dir / "squeeze"

	def squeeze(self, haiku, *args, stdin: bytes | None = None):
		out = io.StringIO()
		with contextlib.redirect_stdout(out):
			rc = squeeze.run(self.ctx, ["what failed", *args], io.BytesIO(stdin or b""), haiku)
		return rc, out.getvalue()

	def command(self, text: str, code: int):
		script = self.repo.tmp / "command.py"
		script.write_text(f"import sys\nsys.stdout.buffer.write({text.encode()!r})\nsys.exit({code})\n", encoding="utf-8")
		return "--", sys.executable, str(script)

	def saved(self) -> list[Path]:
		return list(self.folder.glob("*")) if self.folder.is_dir() else []

	def test_short_output_is_unchanged_and_starts_no_model(self):
		haiku = FakeHaiku()
		self.assertEqual((0, "é ok\r\n\nno newline"), self.squeeze(haiku, stdin="é ok\r\n\nno newline".encode()))
		self.assertEqual(([], []), (haiku.calls, self.saved()))

	def test_the_limit_is_in_characters_and_can_be_set(self):
		self.repo.append_pc("FACTORY_SQUEEZE_MIN=10\nFACTORY_SQUEEZE_MODEL=some-model\n")
		self.ctx, haiku = self.repo.ctx(), FakeHaiku()
		self.assertEqual("é" * 10, self.squeeze(haiku, stdin=("é" * 10).encode())[1])
		self.assertEqual([], haiku.calls)
		self.squeeze(haiku, stdin=b"e" * 11)
		self.assertEqual([("e" * 11, "what failed", "some-model")], haiku.calls)

	def test_long_output_gives_the_short_version_and_the_saved_file(self):
		haiku = FakeHaiku()
		rc, out = self.squeeze(haiku, stdin=LONG.encode())
		[saved] = self.saved()
		self.assertEqual(LONG.encode(), saved.read_bytes())
		self.assertEqual([(LONG, "what failed", "claude-haiku-5-5")], haiku.calls)
		first, last = out.splitlines()
		self.assertEqual((0, "the short version"), (rc, first))
		self.assertIn(saved.as_posix(), last)

	def test_an_answer_over_40_lines_is_cut(self):
		_, out = self.squeeze(FakeHaiku("\n".join(f"kept {n}" for n in range(1, 60))), stdin=LONG.encode())
		lines = out.splitlines()
		self.assertEqual((41, "kept 40"), (len(lines), lines[39]))
		self.assertIn("19 more lines", lines[40])

	def test_the_last_line_says_when_haiku_read_only_a_part(self):
		_, out = self.squeeze(FakeHaiku(), stdin=b"x" * (squeeze.MAX_INPUT + 1))
		self.assertIn("read 400000 of 400001 characters", out.splitlines()[-1])

	def test_the_commands_exit_code_comes_back(self):
		for text in ("short\n", LONG):
			for code in (0, 3):
				with self.subTest(length=len(text), code=code):
					rc, out = self.squeeze(FakeHaiku(), *self.command(text, code))
					self.assertEqual(code, rc)
					self.assertTrue(out.startswith("short\n" if text != LONG else "the short version\n"))

	def test_without_haiku_the_first_40_and_last_60_lines_are_printed(self):
		rc, out = self.squeeze(FakeHaiku(error=squeeze.Unavailable("no answer in 90 seconds")), *self.command(LONG, 4))
		lines, all_lines = out.splitlines(), LONG.splitlines()
		self.assertEqual(4, rc)
		self.assertEqual((all_lines[:40], all_lines[-60:]), (lines[:40], lines[41:-1]))
		self.assertIn("900 lines left out", lines[40])
		self.assertIn("no answer in 90 seconds", lines[-1])
		self.assertIn(self.saved()[0].as_posix(), lines[-1])

	def test_without_haiku_no_line_is_printed_twice(self):
		text = "".join(f"{n} {'x' * 100}\n" for n in range(70))
		_, out = self.squeeze(FakeHaiku(error=squeeze.Unavailable("down")), stdin=text.encode())
		self.assertEqual(text.splitlines(), out.splitlines()[:-1])

	def test_output_that_cannot_be_saved_is_printed_whole_with_the_exit_code(self):
		self.folder.write_text("a file where the folder should be")
		haiku = FakeHaiku()
		with contextlib.redirect_stderr(io.StringIO()) as err:
			self.assertEqual((3, LONG), self.squeeze(haiku, *self.command(LONG, 3)))
		self.assertIn("could not save", err.getvalue())
		self.assertEqual([], haiku.calls)

	def test_saved_files_older_than_3_days_go(self):
		self.folder.mkdir()
		for name, days in (("old.txt", 3.1), ("recent.txt", 2.9)):
			(self.folder / name).write_text(name)
			at = time.time() - days * 86400
			os.utime(self.folder / name, (at, at))
		self.squeeze(FakeHaiku(), stdin=LONG.encode())
		names = {p.name for p in self.saved()}
		self.assertEqual((2, True), (len(names), "recent.txt" in names))

	def test_a_bash_script_without_extension_runs(self):
		script = self.repo.tmp / "tool"
		script.write_text('#!/usr/bin/env bash\necho "ran $1"\nexit 5\n', encoding="utf-8", newline="\n")
		script.chmod(0o755)
		self.assertEqual((5, "ran a b\n"), self.squeeze(FakeHaiku(), "--", str(script), "a b"))

	@unittest.skipUnless(host.WINDOWS, "Windows only")
	def test_a_batch_file_named_by_a_relative_path_runs(self):
		(self.repo.tmp / "build.cmd").write_bytes(b"@echo ran %1\r\n@exit /b 5\r\n")
		self.addCleanup(os.chdir, os.getcwd())
		os.chdir(self.repo.tmp)
		with mock.patch.dict(os.environ, {"NoDefaultCurrentDirectoryInExePath": "1"}):  # as run.py sets it
			for name in ("./build.cmd", "./build"):
				with self.subTest(name=name):
					self.assertEqual((5, "ran a\r\n"), self.squeeze(FakeHaiku(), "--", name, "a"))

	def test_wrong_arguments_and_a_missing_program(self):
		for args in (["--"], ["bash"], ["bash", "--"]):
			with self.subTest(args=args), self.assertRaises(Usage):
				self.squeeze(FakeHaiku(), *args)
		with self.assertRaisesRegex(Die, "no-such-program"):
			self.squeeze(FakeHaiku(), "--", "no-such-program")


class HaikuTest(unittest.TestCase):
	"""The real call, with a Python script in place of the claude program."""

	def ask(self, script: str, text="THE LOG", **kw):
		with mock.patch.object(squeeze, "_claude", lambda *_: [sys.executable, "-c", script]):
			return squeeze.haiku(text, "THE NEED", "m", **kw)

	def test_the_log_and_the_need_go_in_on_stdin(self):
		got = self.ask("import sys; sys.stdout.buffer.write(sys.stdin.buffer.read())", "é LOG")
		self.assertIn("THE NEED", got)
		self.assertIn("é LOG", got)

	def test_a_very_long_log_keeps_its_start_and_its_end(self):
		got = self.ask("import sys; sys.stdout.buffer.write(sys.stdin.buffer.read())", "START" + "x" * 500_000 + "END")
		self.assertIn("START", got)
		self.assertIn("END", got)
		self.assertLess(len(got), squeeze.MAX_INPUT + 1000)

	def test_a_failure_and_an_empty_answer_are_unavailable(self):
		for script in ("import sys; print('usage limit'); sys.exit(1)", "print()"):
			with self.subTest(script=script), self.assertRaises(squeeze.Unavailable):
				self.ask(script)

	def test_a_missing_claude_is_unavailable(self):
		with mock.patch.object(squeeze, "_claude", lambda *_: ["no-such-program"]), self.assertRaises(squeeze.Unavailable):
			squeeze.haiku("log", "need", "m")

	def test_rules_that_cannot_be_written_are_unavailable(self):
		with mock.patch.object(squeeze.tempfile, "TemporaryDirectory", side_effect=OSError("disk full")), self.assertRaisesRegex(squeeze.Unavailable, "disk full"):
			squeeze.haiku("log", "need", "m")

	def test_a_timeout_is_unavailable_and_stops_what_claude_started(self):
		child = "import subprocess, sys, time; subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); time.sleep(60)"
		start = time.monotonic()
		with self.assertRaisesRegex(squeeze.Unavailable, "no answer in 1 seconds"):
			self.ask(child, timeout=1)
		self.assertLess(time.monotonic() - start, 20)

	def test_the_rules_go_in_a_file_and_no_argument_holds_a_line_break(self):
		"""An npm install's claude is a .cmd file on Windows, and cmd.exe ends the command line at the first line break."""
		script = "import json, os, sys; a = sys.argv[1:]; print(json.dumps([a, {f: open(f, encoding='utf-8').read() for f in a if os.path.isfile(f)}]))"
		real = squeeze._claude
		with mock.patch.object(squeeze, "_claude", lambda *a: [sys.executable, "-c", script, *real(*a)[1:]]):
			args, files = json.loads(squeeze.haiku("log", "need", "m"))
		self.assertEqual([], [a for a in args if "\n" in a])
		self.assertEqual([squeeze.SYSTEM], list(files.values()))
		self.assertFalse(any(os.path.exists(f) for f in files))

	def test_the_call_has_no_tools_servers_settings_or_session(self):
		cmd = squeeze._claude("m", Path("rules.txt"))
		self.assertEqual("", cmd[cmd.index("--tools") + 1])
		self.assertEqual("", cmd[cmd.index("--setting-sources") + 1])
		for flag in ("--strict-mcp-config", "--disable-slash-commands", "--no-session-persistence"):
			self.assertIn(flag, cmd)


if __name__ == "__main__":
	unittest.main()
