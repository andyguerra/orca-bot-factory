"""`factory notify`: the call each platform gets, the escaping of what goes into markup, and that it never fails."""
from __future__ import annotations

import contextlib
import io
import subprocess
import sys
import unittest
import xml.etree.ElementTree as ET

from factory import cli, notify
from factory.errors import Usage

TITLE = """needs-human: #30 <a & 'b'>"""
TEXT = """gate failed 3 times: "x < y" & z's $(rm -rf /)"""


class Runner:
	def __init__(self, result=None, error: Exception | None = None):
		self.calls, self.result, self.error = [], result, error

	def __call__(self, cmd, **kw):
		self.calls.append(cmd)
		if self.error:
			raise self.error
		return self.result or subprocess.CompletedProcess(cmd, 0, "", "")


def notify_on(platform: str, runner: Runner, args=(TITLE, TEXT)) -> tuple[int, str]:
	err = io.StringIO()
	with contextlib.redirect_stderr(err):
		rc = notify.run(list(args), platform, runner)
	return rc, err.getvalue()


class CallTest(unittest.TestCase):
	def test_windows_runs_the_shipped_script_with_the_escaped_toast(self):
		cmd = notify.call("win32", TITLE, TEXT)
		self.assertEqual(cmd[:6], ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(notify.SCRIPT)])
		self.assertTrue(notify.SCRIPT.is_file(), "install.sh must ship engine/bin/notify.ps1")
		self.assertEqual(cmd[6], "-Xml")
		xml = cmd[7]
		self.assertNotIn('"', xml)
		self.assertIn("&lt;a &amp; &apos;b&apos;&gt;", xml)
		self.assertIn("&quot;x &lt; y&quot; &amp; z&apos;s", xml)
		texts = [t.text for t in ET.fromstring(xml).iter("text")]
		self.assertEqual(texts, [TITLE, TEXT])

	def test_macos_passes_title_and_text_as_arguments_of_the_script(self):
		cmd = notify.call("darwin", TITLE, TEXT)
		self.assertEqual(cmd[0], "osascript")
		self.assertEqual(cmd[-2:], [TITLE, TEXT])
		self.assertFalse(any(TITLE in a or TEXT in a for a in cmd[:-2]))

	def test_linux_escapes_the_body_markup_and_ends_the_options(self):
		cmd = notify.call("linux", "-t", TEXT)
		self.assertEqual(cmd[0], "notify-send")
		self.assertEqual(cmd[-3:], ["--", "-t", "gate failed 3 times: \"x &lt; y\" &amp; z's $(rm -rf /)"])


class RunTest(unittest.TestCase):
	def test_shows_the_alert(self):
		runner = Runner()
		self.assertEqual(notify_on("darwin", runner), (0, ""))
		self.assertEqual(runner.calls, [notify.call("darwin", TITLE, TEXT)])

	def test_a_missing_program_says_why_and_exits_0(self):
		rc, err = notify_on("linux", Runner(error=FileNotFoundError("notify-send not found")))
		self.assertEqual(rc, 0)
		self.assertIn("no alert shown: notify-send not found", err)

	def test_a_timeout_says_why_and_exits_0(self):
		rc, err = notify_on("win32", Runner(error=subprocess.TimeoutExpired("powershell.exe", 60)))
		self.assertEqual(rc, 0)
		self.assertIn("no alert shown", err)

	def test_a_failed_alert_says_why_and_exits_0(self):
		rc, err = notify_on("win32", Runner(subprocess.CompletedProcess([], 1, "", "LoadXml failed")))
		self.assertEqual(rc, 0)
		self.assertIn("powershell.exe exited 1: LoadXml failed", err)

	def test_needs_human_titles_the_alert_with_the_number_and_says_the_reason(self):
		runner = Runner()
		notify.needs_human(None, "issue#29", "29", "gate failed 3 times: lint", runner)
		self.assertEqual(runner.calls, [notify.call(sys.platform, "needs-human: #29", "gate failed 3 times: lint")])

	def test_needs_human_never_raises(self):
		with contextlib.redirect_stderr(io.StringIO()):
			notify.needs_human(None, "issue#29", "29", "", Runner(error=OSError("gone")))

	def test_needs_a_title_and_a_text(self):
		with self.assertRaises(Usage):
			notify.run(["only a title"], "linux", Runner())

	def test_is_an_engine_command(self):
		self.assertIn("notify", cli.COMMANDS)
		self.assertIn("notify", cli.USAGE)


if __name__ == "__main__":
	unittest.main()
