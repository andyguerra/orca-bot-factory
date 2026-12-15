"""`factory setup-bots` makes the Orca calls that put the scheduler (or one automation per station) in place, and the Orca
command line wrapper builds the arguments Orca expects. Run against a fake Orca; the wrapper against canned answers."""
from __future__ import annotations

import json
import shutil
import subprocess
import unittest
from pathlib import Path

from factory import orca as orca_mod
from factory import setup_bots, stations
from factorytest import TempRepo
from fakes import FakeOrca

TABLE = ("#key\tbot\tname\tchain\teffort\tcron\tgrace\tprecheck\tsection\ttask\n"
	"qa\tBig Head\tQA\tcodex:gpt-x,opus:opus\thigh\t*/15 * * * *\t10\tfactory next-pr qa\tqa\t-\n"
	"digest\tLaurie\tDigest\tsonnet:sonnet\tlow\t0 21 * * *\t720\t-\tshipper\tonly run factory digest\n")


class SetupCase(unittest.TestCase):
	@classmethod
	def setUpClass(cls):
		cls.repo = TempRepo()
		cls.M = f"{cls.repo.tmp.as_posix()}/acme-app"
		cls.B = f"{cls.M}/factory/bin"
		cls.launcher = f"{cls.B}/{stations.LAUNCHER}"
		(cls.repo.factory / "stations.tsv").write_text(TABLE, encoding="utf-8", newline="\n")
		cfg = cls.repo.factory / "config.sh"
		cls.base = cfg.read_text(encoding="utf-8") if cfg.is_file() else ""
		cls.no_slot = cls.repo.tmp / "no-slot.sh"
		cls.bots = cls.repo.tmp / "bots"

	@classmethod
	def tearDownClass(cls):
		cls.repo.__exit__()

	def setUp(self):
		self.orca = FakeOrca()
		self.said: list[str] = []
		shutil.rmtree(self.bots, ignore_errors=True)
		self.bots.mkdir()

	def ctx(self, extra: str = ""):
		(self.repo.factory / "config.sh").write_text(self.base + 'FACTORY_REPO="acme/app"\n'
			f'FACTORY_MAIN_CHECKOUT="{self.M}"\nFACTORY_TZ="Asia/Ho_Chi_Minh"\n{extra}', encoding="utf-8", newline="\n")
		return self.repo.ctx()

	def run_setup(self, ctx, slot: Path | None = None) -> None:
		setup_bots.run(ctx, self.orca, lambda: self.orca.events.append(("seed",)), self.said.append, slot or self.no_slot, self.bots)


class NhipModeTest(SetupCase):
	def test_creates_the_one_automation_after_seeding(self):
		self.run_setup(self.ctx())
		self.assertEqual([("list",), ("seed",), ("create", "acme-app · Nhịp")], self.orca.events)
		c = self.orca.created[0]
		self.assertEqual(("Laurie", "claude", "sonnet", "low", "*/5 * * * *", "Asia/Ho_Chi_Minh", 10),
			(c["bot"], c["agent"], c["model"], c["effort"], c["trigger"], c["timezone"], c["grace"]))
		self.assertEqual(setup_bots.precheck_command(self.B), c["precheck"])
		self.assertEqual(["created acme-app · Nhịp"], self.said)

	def test_alarm_prompt_names_no_shell_syntax(self):
		self.run_setup(self.ctx('FACTORY_CHAT_LANGUAGE="Vietnamese"\n'))
		p = self.orca.created[0]["prompt"]
		self.assertIn("in Vietnamese: what happened, since when, what to do", p)
		self.assertIn("/nhip/error.log", p)
		self.assertIn(f"`git -C {self.M} branch --show-current`", p)
		self.assertIn(self.launcher, p)
		for syntax in ("$(", "${", "&&", "|"):
			self.assertNotIn(syntax, p)

	def test_removes_the_old_station_automations_first(self):
		self.orca.listing = {"result": {"automations": [
			{"id": "o1", "name": "acme-app · QA"}, {"id": "o2", "name": "acme-app · QA (Opus fallback)"},
			{"id": "o3", "name": "acme-app · Digest"}, {"id": "x1", "name": "other · QA"}]}}
		self.run_setup(self.ctx())
		self.assertEqual(["o1", "o2", "o3"], self.orca.removed)
		kinds = [e[0] for e in self.orca.events]
		self.assertEqual(["list", "remove", "remove", "remove", "seed", "create"], kinds)
		self.assertEqual(["removed acme-app · QA", "removed acme-app · QA (Opus fallback)", "removed acme-app · Digest",
			"created acme-app · Nhịp"], self.said)

	def test_updates_the_automation_when_it_exists(self):
		self.orca.listing = {"result": {"automations": [{"id": "n1", "name": "acme-app · Nhịp"}]}}
		self.run_setup(self.ctx())
		self.assertEqual([], self.orca.created)
		self.assertEqual("n1", self.orca.edited[0][0])
		self.assertEqual(setup_bots.precheck_command(self.B), self.orca.edited[0][1]["precheck"])
		self.assertEqual(["updated acme-app · Nhịp"], self.said)

	def test_a_failed_create_stops_with_orcas_message(self):
		self.orca.fail_create = True
		with self.assertRaisesRegex(setup_bots.SetupError, "could not create acme-app · Nhịp: fake error"):
			self.run_setup(self.ctx())

	def test_a_failed_remove_stops(self):
		self.orca.listing = {"result": {"automations": [{"id": "o1", "name": "acme-app · QA"}]}}
		self.orca.fail_remove = True
		with self.assertRaises(setup_bots.SetupError):
			self.run_setup(self.ctx())

	def test_scheduler_must_be_nhip_or_stations(self):
		with self.assertRaisesRegex(setup_bots.SetupError, "FACTORY_SCHEDULER must be nhip or stations"):
			self.run_setup(self.ctx('FACTORY_SCHEDULER="cron"\n'))


class StationsModeTest(SetupCase):
	def test_replaces_nhip_with_one_automation_per_station_and_model(self):
		self.orca.listing = {"result": {"automations": [
			{"id": "n1", "name": "acme-app · Nhịp"},
			{"id": "p1", "name": "acme-app · QA · 30/11 10:00", "once": {"by": "2026-11-30T03:01:00Z"}},
			{"id": "p2", "name": "acme-app · QA · 29/11 10:00", "once": {}, "lastRunAt": "2026-11-29T03:00:00Z"},
			{"id": "p3", "name": "other · QA · 30/11 10:00", "once": {}},
			{"id": "d1", "name": "acme-app · Digest"}]}}
		ctx = self.ctx('FACTORY_SCHEDULER="stations"\n')
		lease = ctx.state_dir / "nhip" / "qa.lease"
		lease.parent.mkdir(parents=True, exist_ok=True)
		lease.write_text("{}")
		self.run_setup(ctx)
		self.assertEqual((["n1"], ["n1", "p1"]), (self.orca.disabled, self.orca.removed))  # not the finished run, not another project's
		self.assertFalse(lease.exists())
		self.assertNotIn(("seed",), self.orca.events)
		qa, qa2 = self.orca.created
		self.assertEqual(("acme-app · QA", "Big Head", "codex", "gpt-x", "*/15 * * * *", 10),
			(qa["name"], qa["bot"], qa["agent"], qa["model"], qa["trigger"], qa["grace"]))
		self.assertEqual(f'"{self.launcher}" lane codex,opus codex "{self.launcher}" next-pr qa', qa["precheck"])
		self.assertEqual(("acme-app · QA (Opus fallback)", "claude", "opus", f'"{self.launcher}" lane codex,opus opus "{self.launcher}" next-pr qa'),
			(qa2["name"], qa2["agent"], qa2["model"], qa2["precheck"]))
		self.assertEqual(f"Project: acme-app ({self.M}, GitHub acme/app). Station: qa. Follow {self.M}/factory/RUN.md. "
			"Start with this one command; its first line WORKTREE=<path> is this run's worktree, then it prints everything "
			f"this station must read: {self.launcher} start qa", qa["prompt"])
		(d_id, d), = self.orca.edited  # the Digest automation exists: updated in place
		self.assertEqual(("d1", "", 720), (d_id, d["precheck"], d["grace"]))
		self.assertIn("Task for this run: only run factory digest.", d["prompt"])
		self.assertEqual(["removed acme-app · Nhịp", "removed pending run p1", "created acme-app · QA",
			"created acme-app · QA (Opus fallback)", "updated acme-app · Digest"], self.said)

	def test_a_factory_command_precheck_runs_through_the_launcher_not_bash(self):
		table = self.repo.factory / "stations.tsv"
		table.write_text(TABLE.splitlines(True)[0] + "ship\tLaurie\tShip\tsonnet:sonnet\tlow\t25,55 * * * *\t10\tfactory next-pr approved\tshipper\t-\n",
			encoding="utf-8", newline="\n")
		try:
			self.run_setup(self.ctx('FACTORY_SCHEDULER="stations"\n'))
		finally:
			table.write_text(TABLE, encoding="utf-8", newline="\n")
		self.assertEqual(f'"{self.launcher}" next-pr approved', self.orca.created[0]["precheck"])

	def test_the_machine_slot_gate_goes_in_front_and_waits_for_daily_jobs(self):
		slot = self.repo.tmp / "slot.sh"
		slot.write_text("#!/bin/sh\nexit 0\n")
		self.run_setup(self.ctx('FACTORY_SCHEDULER="stations"\n'), slot)
		qa, _, digest = self.orca.created
		self.assertIn("slot.sh", qa["precheck"])
		self.assertNotIn("--wait", qa["precheck"])
		self.assertRegex(digest["precheck"], r"slot\.sh\"? --wait$")  # grace 720: a daily job waits its turn


class PstackHookTest(SetupCase):
	"""setup-bots turns pstack's session hook off in the station bots' homes, keeping what their settings already hold (#47)."""

	def home(self, folder: str, name: str, settings: str | None = None) -> Path:
		h = self.bots / folder
		(h / ".claude").mkdir(parents=True)
		(h / "bot.json").write_text(json.dumps({"id": folder, "name": name}), encoding="utf-8")
		if settings is not None:
			(h / ".claude" / "settings.json").write_text(settings, encoding="utf-8")
		return h / ".claude" / "settings.json"

	def settings(self, path: Path) -> dict:
		return json.loads(path.read_text(encoding="utf-8"))

	def test_merges_the_env_key_into_an_existing_settings_file(self):
		path = self.home("big-head", "Big Head", json.dumps({"model": "opus", "env": {"FOO": "1"}, "permissions": {"allow": ["Bash"]}}))
		self.run_setup(self.ctx())
		got = self.settings(path)
		got.pop("hooks")
		self.assertEqual({"model": "opus", "env": {"FOO": "1", "PSTACK_SESSION_HOOK": "off"}, "permissions": {"allow": ["Bash"]}}, got)
		self.assertIn("pstack hook off for Big Head", self.said)

	def test_finds_a_home_by_the_name_in_bot_json_and_skips_bots_off_the_table(self):
		laurie = self.home("laurie-1234", "Laurie")
		other = self.home("monica", "Monica")
		self.run_setup(self.ctx())
		self.assertEqual({"PSTACK_SESSION_HOOK": "off"}, self.settings(laurie)["env"])
		self.assertFalse(other.exists())

	def test_a_second_run_changes_nothing(self):
		path = self.home("laurie", "Laurie", '{"env": {"PSTACK_SESSION_HOOK": "off"}}')
		self.run_setup(self.ctx())
		first, self.said[:] = path.read_text(encoding="utf-8"), []
		self.run_setup(self.ctx())
		self.assertEqual(first, path.read_text(encoding="utf-8"))
		self.assertEqual([], [s for s in self.said if "for Laurie" in s])

	def test_reads_a_settings_file_saved_with_a_bom(self):
		path = self.bots / "laurie" / ".claude" / "settings.json"
		self.home("laurie", "Laurie")
		path.write_bytes(b'\xef\xbb\xbf{"env": {"FOO": "1"}}')
		self.run_setup(self.ctx())
		self.assertEqual({"FOO": "1", "PSTACK_SESSION_HOOK": "off"}, self.settings(path)["env"])

	def test_an_unreadable_settings_file_stops_and_is_left_as_it_was(self):
		for text in ("{not json", "[]", '{"env": "off"}', '{"hooks": []}', '{"hooks": {"PreToolUse": {}}}'):
			with self.subTest(text=text):
				shutil.rmtree(self.bots / "laurie", ignore_errors=True)
				path = self.home("laurie", "Laurie", text)
				with self.assertRaises(setup_bots.SetupError):
					self.run_setup(self.ctx())
				self.assertEqual(text, path.read_text(encoding="utf-8"))


class GuardHookTest(SetupCase):
	"""setup-bots installs the workspace guard as a PreToolUse hook in the station bots' homes, keeping other hooks (#86)."""

	def home(self, settings: dict | None = None) -> Path:
		h = self.bots / "big-head"
		(h / ".claude").mkdir(parents=True)
		(h / "bot.json").write_text(json.dumps({"id": "b", "name": "Big Head"}), encoding="utf-8")
		if settings is not None:
			(h / ".claude" / "settings.json").write_text(json.dumps(settings), encoding="utf-8")
		return h / ".claude" / "settings.json"

	def pre_tool_use(self, path: Path) -> list:
		return json.loads(path.read_text(encoding="utf-8"))["hooks"]["PreToolUse"]

	def test_installs_the_guard_on_shell_calls(self):
		path = self.home()
		self.run_setup(self.ctx())
		self.assertEqual([{"matcher": "Bash|PowerShell", "hooks": [{"type": "command", "command": setup_bots.guard_command(self.B)}]}],
			self.pre_tool_use(path))
		self.assertIn("workspace guard on for Big Head", self.said)

	def test_keeps_other_hooks_and_replaces_an_older_guard_where_it_stands(self):
		other = {"matcher": "Edit", "hooks": [{"type": "command", "command": "lint"}]}
		old = {"matcher": "Bash", "hooks": [{"type": "command", "command": setup_bots.guard_command("/old/factory/bin")}]}
		path = self.home({"hooks": {"PreToolUse": [old, other], "Stop": [other]}})
		self.run_setup(self.ctx())
		got = json.loads(path.read_text(encoding="utf-8"))["hooks"]
		self.assertEqual([setup_bots.guard_command(self.B), "lint"], [g["hooks"][0]["command"] for g in got["PreToolUse"]])
		self.assertEqual([other], got["Stop"])


class PrecheckLineTest(unittest.TestCase):
	def test_sh_line(self):
		self.assertEqual('"/m/factory/bin/factory" tick; [ $? -eq 1 ] && exit 1; exit 0', setup_bots.precheck_command("/m/factory/bin", windows=False))

	def test_cmd_line(self):
		"""Exit code 1 stays 1; 0, 2 or more, and a crash become 0; a missing launcher is tested for, since `call` gives it code 1."""
		self.assertEqual('if not exist "C:\\m\\factory\\bin\\factory.cmd" (exit /b 0) else (call "C:\\m\\factory\\bin\\factory.cmd" tick & '
			"if errorlevel 2 (exit /b 0) else if errorlevel 1 (exit /b 1) else (exit /b 0))",
			setup_bots.precheck_command("C:/m/factory/bin", windows=True))


class CannedOrca(orca_mod.Orca):
	"""The real wrapper with its process call replaced by one canned answer; `calls` lists the arguments it was given."""

	def __init__(self, out: str = "", rc: int = 0, err: str = ""):
		super().__init__("orca")
		self.out, self.rc, self.err = out, rc, err
		self.calls: list[tuple] = []

	def run(self, *args):
		self.calls.append(args)
		return subprocess.CompletedProcess(args, self.rc, self.out, self.err)


class OrcaWrapperTest(unittest.TestCase):
	def test_a_one_off_run(self):
		o = CannedOrca('{"ok":true,"result":{"automation":{"id":"auto-9"}}}')
		got = o.create(bot="Big Head", name="n", agent="codex", model="m", effort="high", prompt="p", timezone="UTC", by="2026-11-30T03:01:00Z")
		self.assertEqual((True, "auto-9", ""), tuple(got))
		self.assertEqual([("automations", "create", "--bot", "Big Head", "--name", "n", "--agent", "codex", "--model", "m", "--effort", "high",
			"--runs-in", "new", "--results-to", "chat", "--once", "--by", "2026-11-30T03:01:00Z", "--timezone", "UTC", "--prompt", "p", "--json")], o.calls)

	def test_a_scheduled_automation_and_its_edit(self):
		o = CannedOrca('{"result":{"automation":{"id":"a1"}}}')
		o.create(bot="B", name="n", agent="claude", model="m", effort="low", prompt="p", timezone="UTC", trigger="*/5 * * * *",
			precheck="chk", grace=10)
		self.assertEqual(("automations", "create", "--bot", "B", "--name", "n", "--agent", "claude", "--model", "m", "--effort", "low",
			"--runs-in", "new", "--results-to", "chat", "--trigger", "*/5 * * * *", "--timezone", "UTC", "--precheck", "chk",
			"--precheck-timeout", "120", "--missed-run-grace-minutes", "10", "--enabled", "--prompt", "p", "--json"), o.calls[0])
		o.edit("a1", agent="claude", model="m", effort="low", prompt="p", timezone="UTC", trigger="*/5 * * * *", precheck="", grace=10)
		self.assertEqual(("automations", "edit", "a1", "--prompt", "p", "--agent", "claude", "--model", "m", "--effort", "low",
			"--trigger", "*/5 * * * *", "--timezone", "UTC", "--missed-run-grace-minutes", "10", "--json"), o.calls[1])

	def test_failures_and_odd_answers(self):
		self.assertEqual((False, None, "boom"), tuple(CannedOrca("", 1, "boom").create(
			bot="B", name="n", agent="a", model="m", effort="e", prompt="p", timezone="UTC", by="x")))
		self.assertEqual((True, None, ""), tuple(CannedOrca("not json").disable("a1")))
		self.assertIsNone(CannedOrca("not json").automations())
		self.assertIsNone(CannedOrca("[]").automations())
		self.assertIsNone(CannedOrca("{}", 1).automations())
		self.assertEqual({"result": {}}, CannedOrca('{"result":{}}').automations())
		self.assertTrue(CannedOrca("").remove("a1"))
		self.assertFalse(CannedOrca("", 1).remove("a1"))

	def test_the_latest_run(self):
		o = CannedOrca('{"result":{"runs":[{"status":"skipped_unavailable","errorCode":"botPaused"}]}}')
		self.assertEqual(("skipped_unavailable", "botPaused"), o.last_run("a1"))
		self.assertEqual(("automations", "runs", "--id", "a1", "--limit", "1", "--json"), o.calls[0])
		self.assertEqual(("running", ""), CannedOrca('{"result":{"runs":[{"status":"running"}]}}').last_run("a1"))
		self.assertEqual(("", ""), CannedOrca('{"result":{"runs":[]}}').last_run("a1"))
		self.assertEqual(("", ""), CannedOrca("garbage", 1).last_run("a1"))

	def test_reading_an_automation_list(self):
		listing = {"result": {"automations": [{"id": "a", "name": "x", "lastRunAt": "t"}, {"id": "b", "name": "y", "lastRunAt": None}]},
			"other": [{"nested": {"name": "z", "id": "c"}}]}
		self.assertEqual({"a": "t", "b": ""}, orca_mod.last_run_at(listing))
		self.assertIsNone(orca_mod.last_run_at({"result": {}}))
		self.assertIsNone(orca_mod.last_run_at({"result": {"automations": [{"name": "no id"}]}}))
		self.assertEqual("c", orca_mod.find_id(listing, "z"))  # found at any depth, like jq's `..`
		self.assertEqual("", orca_mod.find_id(listing, "nobody"))


if __name__ == "__main__":
	unittest.main()
