"""Access to GitHub lost and back (#170): whole ticks with a fake check, alert and flag; and the real check, over programs
that fail, hang or print a token."""
from __future__ import annotations

import json
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

from factory import access, cli, host, notify, owed, tick
from factory.github import GitHubForge
from factory.orca import MARK
from test_needs_you import FakeItems
from test_tick import QA, TickCase, at

REMOTE = access.Failure("remote", "fatal: unable to access: Could not resolve host: github.com")
AUTH = access.Failure("auth", "gh: Bad credentials (HTTP 401)")
DAY = "2026-11-30"


class OutageCase(TickCase):
	def setUp(self):
		super().setUp()
		self.r.table(QA)
		self.r.setslot("qa", f"{DAY} 09:45")
		self.fail: access.Failure | None = REMOTE
		self.checks = 0
		self.alerts: list[tuple[str, str]] = []
		self.alert_error = ""
		self.items = FakeItems(me="Laurie", bots=("Laurie",))

	def check(self) -> access.Failure | None:
		self.checks += 1
		return self.fail

	def alert(self, title: str, text: str) -> str:
		self.alerts.append((title, text))
		return self.alert_error

	def tick(self, when: str, **over) -> int:
		flag = access.Flag(self.items.orca(), "https://github.com/acme/app")
		return self.r.tick(when, **{"access": self.check, "alert": self.alert, "flag": flag, **over})

	def down(self, *times: str) -> list[int]:
		return [self.tick(f"{DAY} {t}") for t in times]

	def blocked(self) -> list[str]:
		return [x["result"] for x in self.r.runs() if x["result"].startswith("blocked")]


class OutageTest(OutageCase):
	def test_one_failed_check_raises_nothing_and_dispatches_nothing(self):
		self.assertEqual([1], self.down("10:01"))
		self.assertEqual((0, [], [], "", []), (self.r.creates(), self.alerts, self.items.items, self.r.error_log(), self.r.runs()))
		self.assertEqual([], self.r.prechecks)
		self.assertEqual(at(f"{DAY} 09:45"), self.r.slot("qa"))

	def test_two_in_a_row_alarm_once_and_the_next_day_only_the_desktop_alert_comes_again(self):
		self.assertEqual([1, 0], self.down("10:01", "10:06"))
		self.assertEqual([1] * 10, self.down(*(f"1{h}:{m}1" for h in (1, 2) for m in range(5))))
		self.assertEqual((1, 1, 1), (len(self.alerts), len(self.items.open()), self.r.error_log().count("alarm:")))
		self.assertEqual([1, 1], [self.tick(f"2026-12-01 {t}") for t in ("00:01", "00:06")])
		self.assertEqual((2, 1, 1), (len(self.alerts), len(self.items.items), self.r.error_log().count("alarm:")))
		self.assertEqual(["blocked:remote"], self.blocked())
		self.assertEqual(0, self.r.creates())

	def test_the_alarm_is_not_swallowed_by_another_alarm_of_the_last_hour(self):
		self.r.tick(f"{DAY} 09:50", table=self.r.repo.tmp / "missing.tsv")
		self.assertEqual([1, 0], self.down("10:01", "10:06"))

	def test_the_owner_is_told_what_to_do(self):
		for fail, do in ((REMOTE, "Check the internet connection"), (AUTH, "Run `gh auth login`")):
			with self.subTest(fail.kind):
				self.setUp()
				self.fail = fail
				self.down("10:01", "10:06")
				self.assertEqual([f"blocked:{fail.kind}"], self.blocked())
				self.assertEqual(fail.note, self.r.runs()[0]["note"])
				(it,) = self.items.open()
				for text in (self.alerts[0][1], it["comments"][0], self.r.error_log()):
					self.assertIn(do, text)
					self.assertIn(fail.note, text)

	def test_access_back_clears_the_outage_and_a_second_one_alarms_again(self):
		self.down("10:01", "10:06")
		self.assertEqual("needs-you", self.items.items[0]["status"])
		self.assertIn("Nothing runs until then.", self.items.items[0]["description"])
		self.assertEqual([], self.items.items[0]["events"])  # no question, so no Approve button
		self.fail = None
		self.assertEqual([1], self.down("10:09"))
		self.assertEqual([], self.items.open())
		self.assertEqual(1, len(self.r.runs("access-back")))
		self.assertFalse((self.r.N / access.FILE).exists())
		self.assertEqual(1, self.r.creates())  # the slot was kept, and is still within its grace
		(self.r.N / "qa.lease").unlink()
		self.fail = AUTH
		self.assertEqual([1, 0], self.down("10:16", "10:21"))
		self.assertEqual((2, 1), (len(self.alerts), len(self.items.open())))

	def test_a_single_failure_between_two_good_checks_leaves_no_trace(self):
		self.down("10:01")
		self.fail = None
		self.down("10:03")
		self.assertEqual([], self.r.runs("access-back"))
		(self.r.N / "qa.lease").unlink()
		self.fail = REMOTE
		self.assertEqual([1], self.down("10:16"))

	def test_after_a_long_outage_the_grace_rule_decides_about_the_slot(self):
		self.down("10:01", "10:06", "10:14")
		self.fail = None
		self.r.table(QA.replace("*/15 * * * *", "0 10 * * *"))
		self.down("11:01")
		self.assertEqual((0, 1), (self.r.creates(), len(self.r.runs("skip-grace"))))

	def test_a_flag_that_fails_does_not_stop_the_desktop_alert_and_is_raised_later(self):
		self.items.fail = {"set"}
		self.assertEqual([1, 0], self.down("10:01", "10:06"))
		self.assertEqual(1, len(self.alerts))
		self.assertIn("Needs you flag: factory: needs-you: orca bot item set: refused", self.r.error_log())
		before = self.r.error_log()
		self.down("10:11")
		self.assertEqual(before, self.r.error_log())  # said once a day, not at every tick
		self.items.fail = set()
		self.down("10:16")
		self.assertEqual(["needs-you"], [i["status"] for i in self.items.items])

	def test_a_desktop_alert_that_fails_or_crashes_does_not_stop_the_flag(self):
		def crash(title, text):
			raise ValueError("embedded null character")
		self.alert_error = "powershell.exe exited 1"
		for over, why in (({}, "desktop alert: powershell.exe exited 1"), ({"alert": crash}, "desktop alert: ValueError: embedded null character")):
			with self.subTest(why):
				self.setUp()
				self.alert_error = "powershell.exe exited 1"
				self.assertEqual([1, 0], [self.tick(f"{DAY} {t}", **over) for t in ("10:01", "10:06")])
				self.assertEqual("needs-you", self.items.items[0]["status"])
				self.assertIn(why, self.r.error_log())

	def test_a_flag_that_cannot_be_closed_is_closed_by_a_later_tick(self):
		self.down("10:01", "10:06")
		self.fail, self.items.fail = None, {"done"}
		self.down("10:09")
		self.assertEqual(1, len(self.items.open()))
		self.items.fail = set()
		self.down("10:16")
		self.assertEqual([], self.items.open())
		self.assertEqual(1, len(self.r.runs("access-back")))

	def test_only_the_outage_flag_is_closed(self):
		other = self.items.item("Laurie", description=MARK, link="https://github.com/acme/app", status="needs-you")
		self.down("10:01", "10:06")
		self.fail = None
		self.down("10:09")
		self.assertEqual([other], self.items.open())

	def test_no_station_due_no_check(self):
		self.r.setslot("qa", f"{DAY} 10:00")
		self.assertEqual([1], self.down("10:06"))
		self.assertEqual(0, self.checks)

	def test_while_access_is_down_nothing_is_fetched_and_a_dropped_station_is_told_later(self):
		self.r.table(QA, QA.replace("qa|", "gone|", 1).replace("|QA|", "|=|"))
		refresh = mock.Mock(return_value=self.r.ctx)
		for t in ("10:01", "10:06"):
			self.tick(f"{DAY} {t}", refresh=refresh)
		refresh.assert_not_called()
		self.assertNotIn("station gone does not start", self.r.error_log())
		self.fail = None
		self.tick(f"{DAY} 11:10", refresh=refresh)
		self.assertIn("station gone does not start", self.r.error_log())

	def test_an_owed_flag_starts_no_alarm_run_while_access_is_down(self):
		owed.owe(self.r.ctx, "pr#7", "https://github.com/acme/app/pull/7", "PR #7: t", "why", "")
		for f in (self.r.ctx.state_dir / "owed-flags").glob("*.json"):
			f.write_text(json.dumps({**json.loads(f.read_text(encoding="utf-8")), "at": 0}), encoding="utf-8")
		self.assertEqual([1, 0], self.down("10:01", "10:06"))
		self.assertNotIn(owed.ALARM, self.r.error_log())
		self.fail = None
		self.assertEqual(0, self.tick(f"{DAY} 11:10"))
		self.assertIn(owed.ALARM, self.r.error_log())

	def test_an_outage_releases_leases_unless_its_tick_alarms_or_has_no_time_left(self):
		self.r.lease("review", f"{DAY} 01:00", "opus", started=True)
		self.tick(f"{DAY} 10:01", monotonic=iter([0.0, *[100.0] * 9]).__next__)
		self.assertTrue(self.r.has_lease("review"))
		self.assertEqual([0], self.down("10:06"))
		self.assertTrue(self.r.has_lease("review"))
		self.down("10:11")
		self.assertFalse(self.r.has_lease("review"))

	def test_an_unreadable_record_does_not_leave_the_flag_up(self):
		self.down("10:01", "10:06")
		(self.r.N / access.FILE).write_text("")
		self.fail, self.items.fail = None, {"done"}
		self.down("10:09")
		self.assertEqual(1, len(self.items.open()))
		self.items.fail = set()
		self.down("10:16")
		self.assertEqual([], self.items.open())
		self.assertFalse((self.r.N / access.FILE).exists())

	def test_an_unreadable_record_counts_as_none(self):
		(self.r.N / access.FILE).write_text("")
		self.assertEqual([1, 0], self.down("10:01", "10:06"))

	def test_the_medic_is_not_woken(self):
		try:
			from line import has_medic
		except ImportError:
			self.skipTest("has-medic is part of a line, not the engine")
		self.items.fail, self.alert_error = {"add"}, "no desktop"
		self.down("10:01", "10:06")
		self.assertEqual(3, len(self.r.error_log().splitlines()))
		self.assertEqual(1, has_medic.run(self.r.repo.ctx(), []))


def git_is(*program: str):
	"""Every git with a time limit is this program instead."""
	real = host._run_for
	return mock.patch.object(host, "_run_for", lambda cmd, seconds, env: real(list(program), seconds, env))


def python(code: str) -> tuple[str, ...]:
	return sys.executable, "-c", code


class CheckTest(unittest.TestCase):
	"""access.check with git replaced by a small program. The sign-in's own command is in test_github.py."""

	def check(self, git: str = "", sign_in: str | None = None, limit: float = 20, env=None) -> access.Failure | None:
		with git_is(*python(git)):
			return access.check(Path("."), lambda seconds: sign_in, env or {}, limit)

	def test_both_fine(self):
		self.assertIsNone(self.check())

	def test_git_goes_first(self):
		self.assertEqual(("remote", "git is down"), self.check("import sys; sys.exit('git is down')", "gh is down"))
		self.assertEqual(("auth", "gh is down"), self.check("", "gh is down"))
		self.assertEqual(("auth", "no error text"), self.check("", ""))

	def test_a_hung_check_ends_at_its_limit_with_what_it_started(self):
		hang = "import subprocess, sys; subprocess.run([sys.executable, '-c', 'import time; time.sleep(30)'])"
		t = time.monotonic()
		self.assertEqual(("remote", "no answer after 0.5 seconds"), self.check(hang, limit=0.5))
		self.assertLess(time.monotonic() - t, 10)

	def test_a_missing_program_is_a_failure(self):
		with git_is("no-such-program-170"):
			self.assertEqual("remote", access.check(Path("."), lambda seconds: None, {}).kind)

	def test_the_note_is_the_error_line_without_tokens(self):
		secret = "hush"
		for line in ("fatal: unable to access 'https://me:hush@github.com/a/b/'", "fatal: https://hush@github.com/a/b",
				"fatal: ghp_hush", "fatal: github_pat_11AA_hush", "fatal: bad token hush"):
			said = f"remote: hello\n{line}\nfix it"
			for name, got in (("git", self.check(f"import sys; sys.exit({said!r})", env={"GH_TOKEN": secret})),
					("sign-in", self.check("", said, env={"GH_TOKEN": secret}))):
				with self.subTest(line, by=name):
					self.assertTrue(got.note.startswith("fatal: "), got.note)
					self.assertNotIn(secret, got.note)
					self.assertIn("***", got.note)

	def test_nothing_can_prompt(self):
		code = ("import os, sys; sys.exit(' '.join(os.environ.get(k, '-') or 'empty' for k in "
			"('GIT_TERMINAL_PROMPT', 'GCM_INTERACTIVE', 'GIT_ASKPASS', 'SSH_ASKPASS_REQUIRE', 'GH_PROMPT_DISABLED')) + repr(sys.stdin.read()))")
		self.assertEqual("0 0 empty never 1''", self.check(code).note)

	def test_the_real_command(self):
		done = subprocess.CompletedProcess([], 0, "", "")
		with mock.patch.object(host, "_run_for", return_value=done) as ran:
			access.check(Path("some-repo"), lambda seconds: None, {})
		self.assertEqual((["git", "-C", "some-repo", "ls-remote", "origin", "HEAD"], access.LIMIT), ran.call_args.args[:2])


class RealDepsTest(OutageCase):
	def test_no_token_reaches_the_log_the_alert_the_flag_or_error_log(self):
		token = "ghp_" + "x" * 20
		with git_is(*python(f"import sys; sys.exit('fatal: https://x:{token}@github.com/a refused {token}')")):
			for t in ("10:01", "10:06"):
				self.tick(f"{DAY} {t}", access=lambda: access.check(Path("."), lambda seconds: None, {}))
		self.assertEqual(1, len(self.alerts))
		said = self.r.error_log() + self.r.ctx.runs.read_text(encoding="utf-8") + repr(self.alerts) + repr(self.items.items)
		self.assertIn("refused ***", said)
		self.assertNotIn(token, said)

	def test_a_real_tick_asks_git_and_then_the_forge(self):
		with git_is(*python("")), mock.patch.object(GitHubForge, "sign_in_error", return_value="gh: Bad credentials (HTTP 401)") as asked:
			self.assertEqual(AUTH, tick.real_deps(self.r.ctx, cli.main, {}).access())
		asked.assert_called_once_with(access.LIMIT)

	def test_a_real_tick_alerts_on_the_desktop(self):
		d = tick.real_deps(self.r.ctx, cli.main, {"ORCA": "my-orca"})
		self.assertEqual(("my-orca", "https://github.com/acme/app"), (d.flag.orca.exe, d.flag.link))
		runner = mock.Mock(return_value=subprocess.CompletedProcess([], 1, "", "no toast"))
		with mock.patch.object(notify.subprocess, "run", runner):
			self.assertIn("no toast", d.alert("t", "x"))
		self.assertEqual(access.LIMIT, runner.call_args.kwargs["timeout"])


if __name__ == "__main__":
	unittest.main()
