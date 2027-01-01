"""The run log writes the bot run log standard, version 1 (factory/spec/bot-run-log-v1.schema.json): every line has the
required fields and only the schema's words, and each station and result gets the same role, outcome and place that
Bot Metrics works out for older lines (its src/runlog.test.ts uses this table too)."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from factory import host, runlog
from factory.cli import FACTORY_DIR
from factorytest import TempRepo

# station | result | ref | role outcome place ("-" = no place)
TABLE = """
stage|ready|issue#1|board moved ready
stage|needs-human|issue#1|board needs-human human
builder-opus|claimed-rework|pr#1|build claimed build
builder-sonnet|opened|pr#1|build opened review
builder-sonnet|escalated|issue#1|build handed-off build
builder-opus|recovered|issue#1|build released ready
builder-opus|recovered|pr#1|build released build
builder-opus|recovered-pr|issue#1|build info review
builder-opus|wip-full|-|build skipped -
builder-opus|ws-warning|-|build info -
builder-opus|lease-lost|build-opus|build skipped -
builder-opus|review-full|-|build skipped -
reviewer|priority-error|-|review failed -
reviewer|join-unknown|pr#1|review failed review
reviewer|joins-wait|-|review skipped -
review|picked|pr#1|review info review
stage|rework:join|pr#1|board moved build
builder-opus|stuck:navigator|pr#1|build needs-human human
gate|fail:verify|0123456789abcdef0123456789abcdef01234567|gate failed -
review|changes|pr#1|review changes build
review|pass|pr#1|review pass qa
qa|needs-mouse|pr#1|qa needs-human human
review|stuck|pr#1|review needs-human human
review|stuck:navigator|pr#1|review needs-human human
review|stale-sha|pr#1|review stale review
review|item-unread|pr#1|review stale review
qa|stale-sha|pr#1|qa stale qa
review|lease-lost|pr#1|review skipped review
qa|lease-lost|pr#1|qa skipped qa
qa-mouse|released|pr#1|qa released -
shipper|merged|pr#1|ship merged done
shipper|blocked:merge|pr#1|ship blocked ship
shipper|skipped:unreadable|pr#1|ship skipped ship
nhip|blocked:auth|github|schedule blocked -
nhip|access-back|github|schedule info -
shipper|blocked:check-failed|pr#1|ship blocked ship
shipper|blocked:check-stuck|pr#1|ship blocked ship
shipper|blocked:gate-timeout|pr#1|ship blocked ship
shipper|waiting|pr#1|ship skipped ship
gate|stopped|0123456789abcdef0123456789abcdef01234567|gate info -
shipper|item-not-closed|issue#3|ship needs-human human
nhip|lease-skipped|review|schedule skipped -
nhip|failed|ship|schedule failed -
jared|posted|issue#3|ops info -
propose|proposed|issue#4|ops opened -
"""

SCHEMA = json.loads((FACTORY_DIR / "spec" / "bot-run-log-v1.schema.json").read_text(encoding="utf-8"))


def schema_problems(line: dict) -> list[str]:
	p = SCHEMA["properties"]
	bad = [f"missing {k}" for k in SCHEMA["required"] if k not in line]
	if line.get("schema") != p["schema"]["const"]:
		bad.append("schema")
	if not re.match(p["time"]["pattern"], line.get("time", "")):
		bad.append("time")
	for k in ("role", "outcome"):
		if line.get(k) not in p[k]["enum"]:
			bad.append(f"{k} {line.get(k)}")
	if "place" in line:
		if line["place"] not in p["place"]["enum"]:
			bad.append(f"place {line['place']}")
		if not re.match(r"^(pr|issue)#[0-9]+$", line["ref"]):
			bad.append(f"place on {line['ref']}")
	r = line.get("rounds")
	if not isinstance(r, int) or isinstance(r, bool) or r < 0:
		bad.append("rounds")
	return bad


def lines(runs: Path) -> list[dict]:
	return [json.loads(x) for x in runs.read_text(encoding="utf-8").splitlines() if x.strip()]


class RunLogTest(unittest.TestCase):
	def test_shared_words(self):
		with TempRepo() as r:
			ctx = r.ctx()
			for row in filter(None, TABLE.strip().splitlines()):
				st, res, ref, want = row.split("|")
				with self.subTest(row=row):
					ctx.runs.unlink(missing_ok=True)
					runlog.append(ctx, st, ref, res, "2", "a note")
					got = lines(ctx.runs)[0]
					self.assertEqual(want, f"{got['role']} {got['outcome']} {got.get('place', '-')}")

	def test_lines_meet_the_schema(self):
		with TempRepo() as r:
			ctx = r.ctx()
			runlog.append(ctx, "review", "pr#9", "pass", "1", "sha=abc")
			runlog.append(ctx, "nhip", "build-opus", "dispatched")
			wt = r.tmp / "bot-reviewer-20261202T000000"  # a run's worktree shares the repo's state folder
			runlog.append(replace(ctx, repo_root=wt, factory_dir=wt / "factory"), "review", "pr#9", "changes", "3")
			got = lines(ctx.runs)
			self.assertEqual(3, len(got))
			self.assertEqual([], [p for line in got for p in schema_problems(line)])
			self.assertEqual([1, 0, 3], [line["rounds"] for line in got])
			self.assertEqual("sha=abc", got[0]["note"])
			self.assertEqual(["-", "-", "bot-reviewer-20261202T000000"], [line.get("ws", "-") for line in got])
			self.assertEqual("bot-run-log/1", SCHEMA["properties"]["schema"]["const"])

	def test_a_line_names_the_chat_that_wrote_it(self):
		with TempRepo() as r, mock.patch.dict(os.environ, {"ORCA_AGENT_SESSION_ID": "abc-123"}):
			ctx = r.ctx()
			self.assertEqual("abc-123", runlog.append(ctx, "builder-opus", "issue#1", "claimed")["session"])
			del os.environ["ORCA_AGENT_SESSION_ID"]
			self.assertNotIn("session", runlog.append(ctx, "builder-opus", "issue#1", "claimed"))
			self.assertEqual([], [p for line in lines(ctx.runs) for p in schema_problems(line)])

	def test_bad_rounds_become_zero(self):
		with TempRepo() as r:
			ctx = r.ctx()
			self.assertEqual(0, runlog.append(ctx, "review", "pr#1", "pass", "x")["rounds"])
			self.assertEqual(0, runlog.append(ctx, "review", "pr#1", "pass", "")["rounds"])

	def test_read_gives_the_lines_oldest_first_and_skips_what_is_not_one(self):
		with TempRepo() as r:
			ctx = r.ctx()
			self.assertEqual([], list(runlog.read(ctx)))  # no file yet
			runlog.append(ctx, "review", "pr#1", "pass")
			with open(ctx.runs, "a", encoding="utf-8") as f:
				f.write("half a li\n[1, 2]\n\n")
			runlog.append(ctx, "qa", "pr#1", "pass")
			self.assertEqual(["review", "qa"], [x["station"] for x in runlog.read(ctx)])

	def test_shell_scripts_write_through_lib_sh(self):
		"""Station scripts keep calling log_run from lib.sh; it hands the line to `factory log-run`."""
		with TempRepo() as r:
			script = r.tmp / "call.sh"
			script.write_text('gh() { :; }; export -f gh\n. factory/bin/lib.sh\nlog_run review pr#4 pass 1 "from bash"\n',
				encoding="utf-8", newline="\n")
			r.install_code()
			out = host.run_bash(script, cwd=r.root)
			self.assertEqual(0, out.returncode, out.stderr)
			got = lines(r.ctx().runs)
			self.assertEqual([("review", "pr#4", "pass", "qa", 1, "from bash")],
				[(x["station"], x["ref"], x["result"], x["place"], x["rounds"], x["note"]) for x in got])

	def test_the_shell_error_trap_waits_for_the_lock(self):
		"""A failing script that sources lib.sh writes errors.log under the same lock as `Context.log_error` (#19)."""
		with TempRepo() as r:
			script = r.tmp / "fail.sh"
			script.write_text("gh() { :; }; export -f gh\n. factory/bin/lib.sh\nfalse\n", encoding="utf-8", newline="\n")
			r.install_code()
			log = r.ctx().logs / "errors.log"
			with host.lock(log.with_name("errors.log.lock")) as held:
				self.assertTrue(held)
				p = subprocess.Popen([host.find_bash(), str(script)], cwd=r.root, stderr=subprocess.PIPE, text=True, encoding="utf-8")
				try:
					message = p.stderr.readline().strip()  # the trap prints it just before it writes the log
					with self.assertRaises(subprocess.TimeoutExpired):
						p.wait(timeout=2)
					self.assertFalse(log.exists())
				except BaseException:
					p.kill()
					raise
			p.communicate(timeout=60)
			self.assertEqual(1, p.returncode)
			self.assertIn("fail.sh:3: false", message)
			self.assertRegex(log.read_text(encoding="utf-8"), rf"\A\d{{4}}-\d\d-\d\dT\d\d:\d\d:\d\dZ {re.escape(message)}\n\Z")

	def test_two_processes_appending_lose_no_line(self):
		"""On Windows a plain append can overwrite another writer's line (#19); `host.append_line` must not."""
		with TempRepo() as r:
			target = r.tmp / "race.log"
			code = ("import sys; from pathlib import Path; from factory import host\n"
				"for i in range(500): host.append_line(Path(sys.argv[1]), sys.argv[2] + str(i) + '\\n')")
			env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(Path(host.__file__).parent.parent), os.environ.get("PYTHONPATH", "")])}
			procs = [subprocess.Popen([sys.executable, "-c", code, str(target), tag], env=env) for tag in ("a", "b")]
			try:
				for p in procs:
					self.assertEqual(0, p.wait(timeout=120))
			finally:
				for p in procs:
					p.kill()
					p.wait()
			got = target.read_text(encoding="utf-8").splitlines()
			self.assertEqual(1000, len(got))
			self.assertEqual({f"{t}{i}" for t in "ab" for i in range(500)}, set(got))


if __name__ == "__main__":
	unittest.main()
