"""bot-metrics (#240): the installed copy of the plugin refreshes its numbers, and only fresh ones are printed. The plugin
here is made up, in a throwaway home and Orca data folder. Most tests stand a Python script in for Node and the plugin's
worker; RealNodeTest runs bot_metrics.mjs itself."""
from __future__ import annotations

import contextlib
import io
import json
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from factory import bot_metrics, cli
from factory.errors import Die
from factory.orca import Orca

INSTALLED, OLDER = "1" * 64, "f" * 64  # by name and by date (see setUp) the older one looks like the newest
RUN_MAIN = "import runpy, sys\nrunpy.run_path(sys.argv[1])\n"  # in place of bot_metrics.mjs: run the plugin's main file
OLD = {"v": 1, "generatedAt": 1000, "days": 7, "totals": {"tokens": 111222333}, "byStation": {"qa": 111222333}, "optimize": []}


def numbers(**changes) -> dict:
	"""A summary.json as the plugin writes it; the stand-in puts the time of its run in generatedAt."""
	return {"v": 1, "generatedAt": "now", "days": 7, "filter": {}, "totals": {"tokens": 5000000},
		"byStation": {"qa": 1000000, "builder-opus": 3000000},
		"optimize": [{"title": "Small idea", "now": 900, "save": 400}, {"title": "Big\nidea", "now": 9000, "save": 4000}], **changes}


class FakePlugins(Orca):
	"""An Orca that only answers `plugin list`."""

	def __init__(self, *plugins: dict):
		super().__init__("orca")
		self.found = list(plugins)

	def run(self, *args, **kw):
		assert args == ("plugin", "list", "--json"), args
		return subprocess.CompletedProcess(args, 0, json.dumps({"ok": True, "result": {"plugins": self.found}}), "")


def listed(status: str = "running", content: str = INSTALLED) -> dict:
	return {"pluginKey": bot_metrics.PLUGIN, "status": status, "source": {"contentHash": content}}


class Case(unittest.TestCase):
	def setUp(self):
		tmp = tempfile.TemporaryDirectory()
		self.addCleanup(tmp.cleanup)
		self.home, self.data = Path(tmp.name) / "home", Path(tmp.name) / "data"
		self.state = self.home / ".orca" / "state" / "bot-metrics"
		self.state.mkdir(parents=True)
		self.summary = self.state / "summary.json"
		self.plugin = self.data / "plugins" / bot_metrics.PLUGIN
		self.install(INSTALLED, "main.py", "raise SystemExit('no refresh set')")
		(self.plugin / "current").write_text(INSTALLED, encoding="utf-8")

	def install(self, content: str, main: str, code: str) -> None:
		(self.plugin / content).mkdir(parents=True, exist_ok=True)
		(self.plugin / content / "orca-plugin.json").write_text(json.dumps({"main": main}), encoding="utf-8")
		(self.plugin / content / main).write_text(code, encoding="utf-8")

	def run_command(self) -> str:
		out = io.StringIO()
		with contextlib.redirect_stdout(out):
			self.assertEqual(bot_metrics.run(FakePlugins(listed()), [], self.home, self.data), 0)
		return out.getvalue()


class BotMetricsTest(Case):
	def setUp(self):
		super().setUp()
		runner = self.home / "run_main.py"
		runner.write_text(RUN_MAIN, encoding="utf-8")
		for p in (mock.patch.object(bot_metrics, "RUNNER", runner),
				mock.patch.object(bot_metrics.shutil, "which", return_value=sys.executable)):
			p.start()
			self.addCleanup(p.stop)

	def worker(self, content: dict, then: str = "", version: str = INSTALLED) -> None:
		"""Make a version's worker write `content` to summary.json, then run the Python line `then`."""
		self.install(version, "main.py", "import json, pathlib, sys, time\n"
			f"d = {content!r}\nif d.get('generatedAt') == 'now': d['generatedAt'] = time.time() * 1000\n"
			f"state = pathlib.Path({str(self.state)!r})\n(state / 'summary.json').write_text(json.dumps(d))\n{then}\n")

	def refused(self, reason: str, orca: Orca | None = None, timeout: float = 30) -> None:
		"""`factory bot-metrics` exits 1, says `reason` in one line and prints nothing else."""
		out, err = io.StringIO(), io.StringIO()
		command = {"bot-metrics": lambda args: bot_metrics.run(orca or FakePlugins(listed()), args, self.home, self.data, timeout)}
		with mock.patch.dict(cli.COMMANDS, command), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
			self.assertEqual(cli.main(["bot-metrics"]), 1)
		self.assertEqual(out.getvalue(), "")
		self.assertRegex(err.getvalue(), rf"\Afactory: bot-metrics: .*{reason}.*\n\Z")

	def test_refreshes_then_prints_the_new_numbers(self):
		self.summary.write_text(json.dumps(OLD), encoding="utf-8")
		self.worker(numbers())
		before = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
		out = self.run_command()
		made = out.splitlines()[0].rpartition(" ")[2]
		self.assertGreaterEqual(made, before)
		self.assertIn("Total: 5,000,000 tokens", out)
		self.assertIn("(7 days", out)
		self.assertNotIn("111,222,333", out)
		self.assertLess(out.index("builder-opus"), out.index("qa"))
		self.assertLess(out.index("about 4,000 of 9,000: Big idea"), out.index("about 400 of 900: Small idea"))
		self.assertIn("do not add them up", out)

	def test_the_output_stays_under_40_lines(self):
		self.worker(numbers(byStation={f"s{i}": i for i in range(60)},
			optimize=[{"title": "t\n" * 50, "now": 9, "save": i} for i in range(60)]))
		out = self.run_command()
		self.assertLess(len(out.splitlines()), 40)
		self.assertIn("and 40 smaller ones", out)

	def test_uses_the_installed_version_not_another_one_on_disk(self):
		self.worker(numbers())
		self.worker(numbers(totals={"tokens": 666}), version=OLDER)  # written last
		self.assertIn("Total: 5,000,000 tokens", self.run_command())

	def test_refuses_a_plugin_that_is_not_installed_or_not_switched_on(self):
		self.worker(numbers())
		self.refused("not installed", FakePlugins({"pluginKey": "someone.else", "status": "running"}))
		for status in ("disabled", "pending", "errored", "a status of a later Orca"):
			with self.subTest(status):
				self.refused("not switched on", FakePlugins(listed(status)))
		self.refused("does not name the version", FakePlugins(listed(content=OLDER)))
		self.assertFalse(self.summary.exists(), "a refused plugin's code ran")

	def test_refuses_when_orca_does_not_answer(self):
		orca = FakePlugins()
		orca.run = mock.Mock(side_effect=subprocess.TimeoutExpired("orca", 30))
		self.refused("Orca did not list its plugins", orca)

	def test_a_failed_refresh_prints_no_old_number_and_leaves_the_plugins_files(self):
		files = {"summary.json": json.dumps(OLD).encode(), "cache-v9.json": b'{"v": 9}'}
		half_done = "(state / 'cache-v9.json').unlink(); (state / 'cache-v10.json').write_text('new')"
		for end, reason in (("sys.exit('the scan\\nbroke')", "the scan broke"), ("time.sleep(60)", "more than 2 seconds")):
			with self.subTest(reason):
				for name, data in files.items():
					(self.state / name).write_bytes(data)
				self.worker(OLD, f"{half_done}; {end}")
				self.refused(reason, timeout=2)
				self.assertEqual({f.name: f.read_bytes() for f in self.state.iterdir()}, files)

	def test_a_failed_refresh_keeps_the_numbers_the_open_panel_wrote_meanwhile(self):
		self.summary.write_text(json.dumps(OLD), encoding="utf-8")
		self.worker(numbers(generatedAt=2000), "sys.exit('broke')")
		self.refused("broke")
		self.assertEqual(json.loads(self.summary.read_text(encoding="utf-8"))["generatedAt"], 2000)

	def test_refuses_without_node(self):
		with mock.patch.object(bot_metrics.shutil, "which", return_value=None):
			self.refused("Node.js is not on PATH")

	def test_refuses_a_file_that_is_missing_unreadable_or_not_newer(self):
		self.worker({}, "(state / 'summary.json').unlink()")
		self.refused("cannot be read")
		self.worker({}, "(state / 'summary.json').write_text('{half')")
		self.refused("cannot be read")
		self.worker(OLD)
		self.refused("not newer")
		ahead = {**OLD, "generatedAt": (time.time() + 3600) * 1000}  # written before the computer's clock was set back
		self.summary.write_text(json.dumps(ahead), encoding="utf-8")
		self.worker(ahead)
		self.refused("not newer")

	def test_refuses_a_format_without_a_number_it_prints(self):
		for change in ({"v": 2}, {"generatedAt": None}, {"days": "7"}, {"totals": {}}, {"byStation": None},
				{"byStation": {"qa": "many"}}, {"optimize": [{"title": "Idea", "now": 9}]}, {"optimize": None}):
			with self.subTest(change):
				self.worker(numbers(**change))
				self.refused("format of .* has changed")


def node_runs_typescript() -> bool:
	node = shutil.which("node")
	return bool(node) and subprocess.run([node, "-e", "process.exit(process.features.typescript && require('module').registerHooks ? 0 : 1)"],
		stderr=subprocess.DEVNULL).returncode == 0


@unittest.skipUnless(node_runs_typescript(), "needs Node 22.18, 23.6 or later")
class RealNodeTest(Case):
	WORKER = """import type { Api } from 'orca/worker'
import { write } from './store.js'
export default function activate(orca: Api): void {
  orca.commands.register('x', async () => '')
  orca.panels.handle('canvas.get', async ({ refresh }: { refresh: boolean }) => {
    await new Promise((r) => setTimeout(r, 50))
    if (await orca.storage.get('budget')) throw new Error('storage is not empty')
    write(FILE, refresh)
  })
}
"""
	STORE = """import * as fs from 'node:fs'
import { made } from './numbers'
export const write = (file: string, ok: boolean): void => {
  if (!ok) throw new Error('not a refresh')
  fs.writeFileSync(file, JSON.stringify(made(Date.now())))
}
"""

	def test_runs_a_typescript_worker_and_waits_for_its_scan(self):
		self.install(INSTALLED, "worker.ts", self.WORKER.replace("FILE", json.dumps(str(self.summary))))
		(self.plugin / INSTALLED / "store.ts").write_text(self.STORE, encoding="utf-8")
		(self.plugin / INSTALLED / "numbers").mkdir()
		(self.plugin / INSTALLED / "numbers" / "index.ts").write_text(
			f"export const made = (generatedAt: number) => ({{ ...{json.dumps(numbers())}, generatedAt }})\n", encoding="utf-8")
		self.assertIn("Total: 5,000,000 tokens", self.run_command())

	def test_says_why_the_worker_failed(self):
		self.install(INSTALLED, "worker.ts", "export default () => { throw new Error('boom') }")
		with self.assertRaisesRegex(Die, "the refresh failed: boom$"):
			self.run_command()


if __name__ == "__main__":
	unittest.main()
