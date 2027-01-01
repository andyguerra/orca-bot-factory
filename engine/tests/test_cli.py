"""factory <command>: the engine's commands first, then the installed line's (its `line` package), then usage."""
from __future__ import annotations

import contextlib
import io
import os
import shutil
import subprocess
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

from factory import cli, host
from factorytest import TempRepo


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


TABLE = ("#key\tbot\tname\tchain\teffort\tcron\tgrace\tprecheck\tsection\ttask\n"
	"qa\tBig Head\tQA\tcodex:gpt-x,opus:opus\thigh\t*/15 * * * *\t10\tfactory lane x y\tqa\t-\n"
	"digest\tLaurie\tDigest\tsonnet:sonnet\tlow\t0 21 * * *\t720\t-\tshipper\tonly run factory digest\n")


def status_problems(d: dict) -> list[str]:
	"""What in `d` breaks factory/spec/factory-status-v1.schema.json (the standard library has no schema validator)."""
	import json
	schema = json.loads((cli.FACTORY_DIR / "spec" / "factory-status-v1.schema.json").read_text(encoding="utf-8"))
	bad = [f"missing {k}" for k in schema["required"] if k not in d]
	strs = lambda o, *keys: isinstance(o, dict) and all(isinstance(o.get(k), str) for k in keys)
	if d.get("schema") != schema["properties"]["schema"]["const"]:
		bad.append("schema")
	if d.get("scheduler") not in schema["properties"]["scheduler"]["enum"]:
		bad.append("scheduler")
	if not isinstance(d.get("line"), str):
		bad.append("line")
	a = d.get("automations")
	if a is not None and not (isinstance(a, list) and all(strs(x, "name", "id") and isinstance(x.get("enabled"), bool) for x in a)):
		bad.append("automations")
	if not isinstance(d.get("paused"), bool):
		bad.append("paused")
	t = d.get("last_tick")
	if t is not None and (not isinstance(t, int) or isinstance(t, bool)):
		bad.append("last_tick")
	if not (isinstance(d.get("stations"), list) and all(strs(x, "key", "bot") for x in d["stations"])):
		bad.append("stations")
	return bad


class StatusCase(unittest.TestCase):
	"""factory status, pause, resume and stations check: the panel's only way into engine state (ADR 0001)."""

	def setUp(self):
		from factorytest import TempRepo
		self.repo = TempRepo()
		self.addCleanup(self.repo.close)
		(self.repo.factory / "stations.tsv").write_text(TABLE, encoding="utf-8", newline="\n")
		self.base = (self.repo.factory / "config.sh").read_text(encoding="utf-8")

	def ctx(self, extra: str = "", main: bool = True):
		m = f'FACTORY_MAIN_CHECKOUT="{self.repo.tmp.as_posix()}/acme-app"\n' if main else 'FACTORY_MAIN_CHECKOUT=""\n'
		(self.repo.factory / "config.sh").write_text(self.base + 'FACTORY_REPO="acme/app"\n' + m + extra, encoding="utf-8", newline="\n")
		return self.repo.ctx()


class StatusTest(StatusCase):
	def test_reports_the_automations_setup_bots_made_in_either_mode(self):
		from factory import setup_bots, status
		from fakes import FakeOrca
		for mode in ("nhip", "stations"):
			with self.subTest(mode=mode):
				ctx = self.ctx(f'FACTORY_SCHEDULER="{mode}"\n')
				orca = FakeOrca()
				setup_bots.run(ctx, orca, lambda: None, lambda _: None, self.repo.tmp / "no-slot.sh", self.repo.tmp / "no-bots")
				made = [c["name"] for c in orca.created]
				orca.listing = {"result": {"automations": [{"id": f"a{i}", "name": n, "enabled": i > 0} for i, n in enumerate(made)]
					+ [{"id": "z", "name": "other-app · Nhịp", "enabled": True}]}}
				s = status.status(ctx, orca)
				self.assertEqual([], status_problems(s))
				self.assertEqual(mode, s["scheduler"])
				self.assertEqual(made, [a["name"] for a in s["automations"]])
				self.assertEqual([False] + [True] * (len(made) - 1), [a["enabled"] for a in s["automations"]])
				self.assertEqual([{"key": "qa", "bot": "Big Head"}, {"key": "digest", "bot": "Laurie"}], s["stations"])

	def test_automations_are_null_when_orca_does_not_answer_or_the_install_is_fresh(self):
		from factory import status
		from fakes import FakeOrca

		class Gone(FakeOrca):
			def automations(self):
				raise FileNotFoundError("orca")
		silent = FakeOrca()
		silent.listing = None
		for orca, main in ((silent, True), (Gone(), True), (FakeOrca(), False)):
			s = status.status(self.ctx(main=main), orca)
			self.assertEqual(([], None), (status_problems(s), s["automations"]))
		self.assertEqual(None, status.status(self.ctx(), FakeOrca())["last_tick"])
		(self.repo.ctx().state_dir / "nhip").mkdir(parents=True, exist_ok=True)
		(self.repo.ctx().state_dir / "nhip" / "last").write_text("1700000000\n")
		self.assertEqual(1700000000, status.status(self.ctx(), FakeOrca())["last_tick"])

	def test_the_PCs_table_is_the_one_reported(self):
		from factory import status
		from fakes import FakeOrca
		(self.repo.factory / "stations.tsv").write_text(TABLE, encoding="utf-8", newline="\n")
		self.repo.add_entry(path=self.repo.root, stations="mine\tMonica\tMine\topus:opus\thigh\t5 * * * *\t10\t-\tqa\t-\n")
		self.assertEqual([{"key": "mine", "bot": "Monica"}], status.status(self.ctx(), FakeOrca())["stations"])

	def test_the_command_prints_one_json_object_and_exits_0(self):
		import json
		self.ctx()
		p = self.repo.run_factory("status", "--json")  # the fake orca answers automations list with an error
		self.assertEqual(0, p.returncode, p.stderr)
		s = json.loads(p.stdout)
		self.assertEqual(([], None), (status_problems(s), s["automations"]))
		self.assertEqual(2, self.repo.run_factory("status").returncode)


class PauseTest(StatusCase):
	def test_pause_then_resume(self):
		from factory import status
		from fakes import FakeOrca
		ctx = self.ctx()
		self.assertEqual(0, self.repo.run_factory("pause").returncode)
		paused = ctx.state_dir / "nhip" / "paused"
		first = paused.read_text()
		self.assertTrue(status.status(ctx, FakeOrca())["paused"])
		status.pause(ctx)
		self.assertEqual(first, paused.read_text())  # a second pause keeps the time the 24-hour reminder counts from
		self.assertEqual(0, self.repo.run_factory("resume").returncode)
		self.assertFalse(status.status(ctx, FakeOrca())["paused"])
		status.resume(ctx)

	def test_a_run_can_finish_and_the_owner_can_pause_while_the_settings_are_broken(self):
		from factory import lease
		state = self.ctx().state_dir
		lease.write(state, "qa", 1000, 900, "auto-1", "codex")
		self.repo.append_config("not a setting line\n")
		for args in (("lease", "start", "qa:1000"), ("log-run", "qa", "pr#1", "pass"), ("log-error", "boom"), ("pause",)):
			p = self.repo.run_factory(*args)
			self.assertEqual((0, b""), (p.returncode, p.stderr), args)
		self.assertTrue((state / "nhip" / "paused").is_file())
		self.assertIn("boom", (state / "logs" / "errors.log").read_text(encoding="utf-8"))
		self.assertIn('"ref":"pr#1"', (state / "runs.jsonl").read_text(encoding="utf-8"))
		for args in (("resume",), ("lease", "done", "qa:1000")):
			self.assertEqual(0, self.repo.run_factory(*args).returncode, args)
		self.assertFalse((state / "nhip" / "paused").exists())
		self.assertIsNone(lease.read(state, "qa"))
		self.assertEqual(1, self.repo.run_factory("status", "--json").returncode)


class StationsCheckTest(unittest.TestCase):
	def check(self, text: str) -> list[str]:
		import tempfile
		from pathlib import Path
		from factory import status
		with tempfile.TemporaryDirectory() as d:
			f = Path(d, "stations.tsv")
			f.write_text(text, encoding="utf-8", newline="\n")
			return status.check_stations(f, cli.FACTORY_DIR / "bin", cli._find)

	def test_accepts_the_shipped_table(self):
		self.assertEqual([], self.check((cli.FACTORY_DIR / "tests" / "shipped-stations.tsv").read_text(encoding="utf-8")))
		self.assertEqual([], self.check(TABLE))

	def test_equals_takes_the_programs_value_and_is_refused_where_it_may_not_be(self):
		row = "ship\tLaurie\t=\tscript:-\t-\t0 21 * * *\t=\t= \t=\t="
		self.assertEqual([], self.check(row + "\n"))
		self.assertEqual(["line 1: station ship bot may not be `=`: write its value",
			"line 2: station gone does not start: it has a `=` cell, and the program's table has no station gone"],
			self.check(row.replace("Laurie", "=") + "\n" + row.replace("ship", "gone") + "\n"))

	def test_names_each_bad_line(self):
		rows = TABLE.splitlines()
		bad = "\n".join([rows[0], rows[1].replace("*/15 * * * *", "*/15 * * *"), "short\trow", rows[2].replace("\t-\tshipper", "\tnot-a-script.sh\tshipper"),
			rows[2].replace("0 21", "61 21"), rows[1].replace("factory lane", "factory no-such-command")]) + "\n"
		self.assertEqual([
			"line 2: station qa schedule '*/15 * * *' is not a 5-field cron expression",
			"line 3: a station row needs at least 6 TAB-separated columns: 'short\\trow'",
			"line 4: station digest precheck 'not-a-script.sh' is neither a script in factory/bin nor a factory command",
			"line 5: key digest is used twice",
			"line 5: station digest schedule '61 21 * * *' is not a 5-field cron expression",
			"line 6: key qa is used twice",
			"line 6: station qa precheck 'factory no-such-command x y' is neither a script in factory/bin nor a factory command"], self.check(bad))

	def test_a_script_station_needs_a_factory_command_and_no_model(self):
		row = "ship\tLaurie\tShip\tscript:-\t-\t0 21 * * *\t10\t-\tshipper\t"
		self.assertEqual([], self.check(row + "status --json\n"))
		for task in ("no-such-command", "only run factory ship", "-"):
			(problem,) = self.check(row + task + "\n")
			self.assertIn("is not a factory command", problem)
		(problem,) = self.check((row + "status\n").replace("script:-", "script:-,opus:opus"))
		self.assertIn("a script station's chain is exactly script:-", problem)

	def test_refuses_a_table_without_stations(self):
		(problem,) = self.check("# none\n")
		self.assertIn("lists no station", problem)

	def test_names_a_malformed_effort_cell(self):
		rows = TABLE.splitlines()
		good = rows[1].replace("\thigh\t", "\tmedium,rework:high\t")
		bad = "\n".join([rows[0], good, *(good.replace("medium,rework:high", e).replace("qa\t", f"q{i}\t", 1)
			for i, e in enumerate(["medium,high", "medium,rework:", ",rework:high", "medium, rework:high", "medium,rework:high,rework:max", "medium,rework:high:x"], 3))]) + "\n"
		form = "is not <effort> or <effort>,<word>:<effort>,..."
		self.assertEqual([
			f"line 3: station q3 effort 'medium,high' {form}",
			f"line 4: station q4 effort 'medium,rework:' {form}",
			f"line 5: station q5 effort ',rework:high' {form}",
			f"line 6: station q6 effort 'medium, rework:high' {form}",
			"line 7: station q7 effort 'medium,rework:high,rework:max' names rework twice",
			f"line 8: station q8 effort 'medium,rework:high:x' {form}"], self.check(bad))

	def test_the_command_exits_1_with_the_problems_on_stdout(self):
		import subprocess
		import sys
		import tempfile
		from pathlib import Path
		with tempfile.TemporaryDirectory() as d:
			f = Path(d, "s.tsv")
			f.write_text("short\trow\n", encoding="utf-8")
			p = subprocess.run([sys.executable, "-I", str(cli.FACTORY_DIR / "py" / "run.py"), "stations", "check", str(f)],
				capture_output=True, text=True)
		self.assertEqual((1, "line 1: a station row needs at least 6 TAB-separated columns: 'short\\trow'\n"), (p.returncode, p.stdout))


class InstalledLineTest(unittest.TestCase):
	def test_the_dev_line_commands_are_found(self):
		line = cli._line()
		if line is None:
			self.skipTest("no line installed")
		self.assertTrue({"claim", "digest", "has-liaison", "has-medic", "has-qa-batch", "has-review", "has-work", "liaison-feed", "liaison-post",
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
			r.install_code()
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


@unittest.skipUnless(host.WINDOWS, "Windows only")
class StartFolderTest(unittest.TestCase):
	"""Advisory GHSA-3h66-66xg-xqfm, section A."""

	def outputs(self, names: tuple[str, ...], launcher: bool, **more: str) -> list[tuple[int, bytes]]:
		"""What `factory settings` gives from each of the two folders; `more` goes in its environment."""
		env = {k: v for k, v in os.environ.items() if k.upper() not in ("NODEFAULTCURRENTDIRECTORYINEXEPATH", "FACTORY_PYTHON")} | more
		got = []
		with TempRepo() as r:
			r.install_code()
			for folder, held in (("empty", ()), ("full", names)):
				(r.tmp / folder).mkdir()
				for name in held:
					shutil.copyfile(Path(os.environ["SystemRoot"]) / "System32" / "whoami.exe", r.tmp / folder / f"{name}.exe")
				start = [str(r.factory / "bin" / "factory.cmd")] if launcher else [sys.executable, "-I", str(r.factory / "py" / "run.py")]
				p = subprocess.run([*start, "settings"], cwd=r.tmp / folder, env=env, capture_output=True)
				got.append((p.returncode, p.stdout + p.stderr))
		self.assertEqual(0, got[0][0], got[0][1])
		return got

	def test_run_py_gives_the_same_output_from_any_folder(self):
		empty, full = self.outputs(("git",), launcher=False)
		self.assertEqual(empty, full)

	def test_factory_cmd_gives_the_same_output_from_any_folder(self):
		empty, full = self.outputs(("py", "python"), launcher=True)
		self.assertEqual(empty, full)

	def test_factory_cmd_without_the_py_launcher_gives_the_same_output_from_any_folder(self):
		folders = [str(Path(sys.executable).parent), *os.environ["PATH"].split(os.pathsep)]
		path = os.pathsep.join(p for p in folders if p and not (Path(p) / "py.exe").is_file())
		empty, full = self.outputs(("py",), launcher=True, PATH=path)
		self.assertEqual(empty, full)
