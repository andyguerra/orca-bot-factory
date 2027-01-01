"""A run's workspace and cleanup: `factory start` makes the workspace through Orca (a fake here) and prints WORKTREE=<path>
then the brief, `factory cleanup` removes finished worktrees, and neither ever deletes what a link inside a worktree
points at.

Each scenario class builds its repo once in setUpClass and runs the command once, with one check per test method. Process
spawns are slow on Windows, so everything runs in-process except the CLI tests at the end.
"""
from __future__ import annotations

import io
import os
import tempfile
import time
import unittest
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from unittest import mock

from factory import brief, cleanup, clock, config, context, has_improve, host, lease, runlog, settings, workspace
from factory import orca as orca_mod
from factory.errors import Die
from factory.orca import Orca
from factorytest import TempRepo
from fake_orca import make_worktree
from fakes import FakeOrca

RUN_MD = "# Run\nOne command. Nhịp dispatches it.\n"
RUN_LINE_MD = "# Line\nline notes\n"
CONFIG_SH = 'FACTORY_REPO="acme/app"\nFACTORY_OWNER="acme"\nFACTORY_BASE="main"\n'
SETTINGS = "FACTORY_BASE=main\n"
SETTINGS_HEADING = "\n===== The settings, all layers combined (factory/defaults/config.sh says what each one does)\n"
PLAYBOOK_MD = """# Playbook
text before any section is never printed

## Stages
stages text

## Builder
builder text
### Sub heading stays inside Builder
more builder text

## QA
qa text

## Shipper
shipper text
"""
BRIEF_TSV = "# a comment row\nbuilder-*\t^## (Stages|Builder)\t1\nqa\t^## (Stages|QA)\t0\n\nshipper\t^## Shipper\t\n*\t^## Stages\t1\n"
TEAM_RULES = "\n(Team rules and the other sections: factory/PLAYBOOK.md. Read more only when a section above points there.)\n"


def write_factory_files(factory: Path) -> None:
	"""A small, known factory/ so the brief's text is the same wherever the tests run."""
	(factory / "roles").mkdir(parents=True, exist_ok=True)
	for name, text in {"RUN.md": RUN_MD, "RUN-line.md": RUN_LINE_MD, "config.sh": CONFIG_SH, "PLAYBOOK.md": PLAYBOOK_MD,
			"brief.tsv": BRIEF_TSV, "roles/qa.md": "qa role notes\n"}.items():
		(factory / name).write_text(text, encoding="utf-8", newline="\n")


def make_repo(shared_target: str = "target") -> TempRepo:
	"""A repo with a known factory/ and an AGENTS.md, pushed to origin, whose worktrees may share a build folder."""
	r = TempRepo()
	write_factory_files(r.factory)
	(r.root / "AGENTS.md").write_text("agents rules\n", encoding="utf-8", newline="\n")
	r.exclude("/target")  # like the project's .gitignore line for the shared build folder
	for code in ("bin", "py", "spec", "tests"):  # the engine's code stays in the repo copy but out of the commit: worktrees stay small and fast
		r.exclude(f"/factory/{code}/")
	r.publish()
	r.append_pc(f'FACTORY_SHARED_TARGET="{shared_target}"\n')
	return r


def brief_of(r: TempRepo, worktree: Path, station: str) -> str:
	s = r.settings()
	return brief.build(worktree / "factory", station, settings.shell(s), config.role_notes(s, station)[0])


def add_worktree(r: TempRepo, name: str) -> Path:
	d = r.wt / f"bot-{name}"
	r.git("worktree", "add", "-q", "--detach", str(d), "main")
	return d


def age(d: Path, hours: int = 5) -> None:
	"""Make the worktree look `hours` old to the sweep. Do it last: a new file in the folder changes its time."""
	t = time.time() - hours * 3600
	os.utime(d, (t, t))


def fill(folder: Path, name: str = "big") -> Path:
	folder.mkdir(parents=True, exist_ok=True)
	f = folder / name
	f.write_text("b\n", encoding="utf-8")
	return f


class ScenarioTest(unittest.TestCase):
	"""Base of the classes that build a repo once for all their methods."""
	r: TempRepo

	@classmethod
	def build(cls, shared_target: str = "target") -> TempRepo:
		cls.r = make_repo(shared_target)
		cls.addClassCleanup(cls.r.close)
		return cls.r

	def swept(self, d: Path) -> str:
		return "kept" if d.exists() else "gone"


class BriefTest(unittest.TestCase):
	"""brief.build prints the sections brief.tsv names for the station, and AGENTS.md only when the row says so."""

	def setUp(self):
		tmp = tempfile.TemporaryDirectory()
		self.addCleanup(tmp.cleanup)
		self.root = Path(tmp.name).resolve()
		self.factory = self.root / "factory"
		write_factory_files(self.factory)
		(self.root / "AGENTS.md").write_text("agents rules\n", encoding="utf-8")

	def build(self, station: str) -> str:
		notes = [config.RoleNote("qa", "program", Path("factory/defaults/roles/qa.md"), "qa role notes\n"),
			config.RoleNote("qa", "pc", Path("/home/roles/qa.md"), "mine\n")]
		return brief.build(self.factory, station, SETTINGS, notes if station == "qa" else [])

	def test_a_code_station_gets_its_sections_and_agents_md(self):
		want = ("===== factory/RUN.md\n" + RUN_MD + "\n===== factory/RUN-line.md\n" + RUN_LINE_MD + SETTINGS_HEADING + SETTINGS
			+ "\n===== factory/PLAYBOOK.md (only the sections of station builder-opus)\n"
			"## Stages\nstages text\n\n## Builder\nbuilder text\n### Sub heading stays inside Builder\nmore builder text\n\n"
			"\n===== AGENTS.md\nagents rules\n" + TEAM_RULES)
		self.assertEqual(want, self.build("builder-opus"))

	def test_a_station_that_does_not_change_code_skips_agents_md_and_gets_its_role_notes(self):
		want = ("===== factory/RUN.md\n" + RUN_MD + "\n===== factory/RUN-line.md\n" + RUN_LINE_MD + SETTINGS_HEADING + SETTINGS
			+ "\n===== factory/defaults/roles/qa.md (the program's notes)\nqa role notes\n"
			"\n===== /home/roles/qa.md (the owner's notes on this PC)\nmine\n"
			"\n===== factory/PLAYBOOK.md (only the sections of station qa)\n## Stages\nstages text\n\n## QA\nqa text\n\n"
			f"\n(This station does not change code, so AGENTS.md is not printed; read {self.root.as_posix()}/AGENTS.md if needed.)\n"
			+ TEAM_RULES)
		self.assertEqual(want, self.build("qa"))

	def test_first_matching_row_wins_and_comment_and_blank_rows_are_skipped(self):
		self.assertEqual(("^## (Stages|Builder)", True), brief.row_for(BRIEF_TSV, "builder-sonnet"))
		self.assertEqual(("^## (Stages|QA)", False), brief.row_for(BRIEF_TSV, "qa"))
		self.assertEqual(("^## Stages", True), brief.row_for(BRIEF_TSV, "anything-else"))
		self.assertEqual(("^## Shipper", True), brief.row_for(BRIEF_TSV, "shipper"), "an empty third column means AGENTS.md is printed")
		self.assertEqual(("^## Stages", True), brief.row_for("# only a comment\n", "qa"))

	def test_a_brief_tsv_with_windows_line_endings_reads_the_same(self):
		self.assertEqual(brief.row_for(BRIEF_TSV, "qa"), brief.row_for(BRIEF_TSV.replace("\n", "\r\n"), "qa"))

	def test_without_brief_tsv_a_station_gets_the_stages_and_agents_md(self):
		(self.factory / "brief.tsv").unlink()
		out = self.build("qa")
		self.assertIn("## Stages\nstages text\n", out)
		self.assertNotIn("## QA", out)
		self.assertIn("===== AGENTS.md\nagents rules\n", out)

	def test_the_optional_files_are_left_out_when_missing(self):
		(self.factory / "RUN-line.md").unlink()
		(self.root / "AGENTS.md").unlink()
		out = self.build("builder-opus")
		self.assertNotIn("RUN-line.md", out)
		self.assertNotIn("roles/", out)
		self.assertIn("\n(No AGENTS.md at the repo root.)\n", out)

	def test_sections_stop_at_the_next_heading_and_skip_the_text_before_the_first(self):
		self.assertEqual("## Stages\nstages text\n\n", brief.sections(PLAYBOOK_MD, "^## Stages"))
		self.assertEqual("## B\nx\n", brief.sections("pre\n## A\na\n## B\nx", "B"), "a last line without a newline still gets one")

	def test_a_file_without_a_final_newline_does_not_run_into_the_next_heading(self):
		(self.factory / "RUN.md").write_text("run", encoding="utf-8")
		self.assertIn("===== factory/RUN.md\nrun\n===== factory/RUN-line.md\n", self.build("qa"))

	def test_a_factory_folder_missing_RUN_md_is_refused_and_says_so(self):
		(self.factory / "RUN.md").unlink()
		with self.assertRaisesRegex(Die, "RUN.md not found"):
			self.build("qa")


class SweepTest(ScenarioTest):
	"""The sweep at the start of a run: removes old, clean, pushed worktrees and nothing else."""

	@classmethod
	def setUpClass(cls):
		r = cls.build()
		cls.dirs = {n: add_worktree(r, n) for n in ("oldclean", "olddirty", "oldunpushed", "young", "current")}
		cls.dirs["orcamade"] = make_worktree(str(r.root), "main", "bot-orcamade")
		(cls.dirs["olddirty"] / "f.txt").write_text("x\n", encoding="utf-8")
		r.git("commit", "-q", "--allow-empty", "-m", "local", cwd=cls.dirs["oldunpushed"])
		for n in ("oldclean", "olddirty", "oldunpushed", "current", "orcamade"):
			age(cls.dirs[n])
		cls.rc = cleanup.run(r.ctx(), [], here=cls.dirs["current"], out=io.StringIO(), err=io.StringIO(), orca=FakeOrca())

	def test_finishes(self):
		"""finishes"""
		self.assertEqual(0, self.rc)

	def test_old_clean_pushed_is_removed(self):
		"""old+clean+pushed: removed"""
		self.assertEqual("gone", self.swept(self.dirs["oldclean"]))

	def test_old_in_orcas_workspace_folder_is_removed(self):
		"""Orca makes a run's workspace in its own folder, not in <main>-wt."""
		self.assertEqual("gone", self.swept(self.dirs["orcamade"]))

	def test_old_dirty_is_kept(self):
		"""old+dirty: kept"""
		self.assertEqual("kept", self.swept(self.dirs["olddirty"]))

	def test_old_unpushed_head_is_kept(self):
		"""old+unpushed HEAD: kept"""
		self.assertEqual("kept", self.swept(self.dirs["oldunpushed"]))

	def test_young_is_kept(self):
		"""young: kept"""
		self.assertEqual("kept", self.swept(self.dirs["young"]))

	def test_the_running_runs_worktree_is_kept(self):
		"""running run's worktree: kept"""
		self.assertEqual("kept", self.swept(self.dirs["current"]))

	def test_the_age_limit_comes_from_FACTORY_WT_MAX_AGE_HOURS(self):
		"""The sweep's age limit is a setting (FACTORY_WT_MAX_AGE_HOURS), not 3 hours in the code."""
		r = self.r
		d = add_worktree(r, "sixhours")
		age(d, 6)
		r.append_pc('FACTORY_WT_MAX_AGE_HOURS="12"\n')
		cleanup.run(r.ctx(), [], here=self.dirs["current"], out=io.StringIO(), err=io.StringIO(), orca=FakeOrca())
		self.assertEqual("kept", self.swept(d))
		r.append_pc('FACTORY_WT_MAX_AGE_HOURS="5"\n')
		cleanup.run(r.ctx(), [], here=self.dirs["current"], out=io.StringIO(), err=io.StringIO(), orca=FakeOrca())
		self.assertEqual("gone", self.swept(d))


class HeldWorkspaceTest(ScenarioTest):
	"""#228: the sweep leaves the workspace a lease names, however old."""

	@classmethod
	def setUpClass(cls):
		r = cls.build()
		state = r.ctx().state_dir
		cls.held, cls.unnamed = add_worktree(r, "held"), add_worktree(r, "unnamed")
		host.link_dir(fill(r.wt / ".targets" / "qa").parent, cls.held / "target")
		for key, ws in (("qa", cls.held.name), ("ship", "")):
			lease.write(state, key, 1000, 900, "auto-1", "codex")
			lease.start(state, lease.Token(key, 1000), ws=ws)
		age(cls.held)
		age(cls.unnamed)

		def clean(*paths: str) -> dict[str, bool]:
			cleanup.run(r.ctx(), list(paths), here=r.tmp, out=io.StringIO(), err=io.StringIO(), orca=FakeOrca())
			return {"held": cls.held.exists(), "unnamed": cls.unnamed.exists()}
		good = lease.path(state, "ship").read_text(encoding="utf-8")
		lease.path(state, "ship").write_text("not json", encoding="utf-8")
		cls.unreadable = clean()
		lease.path(state, "ship").write_text(good, encoding="utf-8")
		cls.after_sweep = clean()
		cls.held_target = host.is_link(cls.held / "target")
		cls.after_own_cleanup = clean(str(cls.held))

	def test_a_lease_that_cannot_be_read_keeps_every_workspace(self):
		self.assertEqual({"held": True, "unnamed": True}, self.unreadable)

	def test_the_sweep_removes_only_the_workspace_no_lease_names(self):
		self.assertEqual({"held": True, "unnamed": False}, self.after_sweep)

	def test_the_held_workspace_keeps_its_build_folder(self):
		self.assertTrue(self.held_target)

	def test_a_run_removes_its_own_workspace_while_it_holds_its_lease(self):
		self.assertFalse(self.after_own_cleanup["held"])


class EndOfRunTest(ScenarioTest):
	"""RUN.md step 5: remove the finished run's worktree at once, even if young; a dirty one stays but loses target/."""

	@classmethod
	def setUpClass(cls):
		r = cls.build()
		cls.done, cls.dirty = add_worktree(r, "donenow"), add_worktree(r, "donedirty")
		cls.orca_made = make_worktree(str(r.root), "main", "bot-orcamade")
		for d in (cls.done, cls.dirty):
			fill(d / "target")
		(cls.dirty / "f.txt").write_text("x\n", encoding="utf-8")
		cls.orca = FakeOrca()
		cls.rc = cleanup.run(r.ctx(), [str(cls.done), str(cls.dirty), str(cls.orca_made), str(r.tmp)], here=r.tmp, out=io.StringIO(), err=io.StringIO(), orca=cls.orca)

	def test_finishes(self):
		"""end of run: finishes"""
		self.assertEqual(0, self.rc)

	def test_clean_and_pushed_is_removed_through_orca_even_when_young(self):
		"""end of run: clean+pushed (young): removed"""
		self.assertEqual("gone", self.swept(self.done))
		self.assertEqual([self.done.as_posix(), self.orca_made.as_posix()], self.orca.removed_worktrees,
			"Orca removed them, and nothing else")
		self.assertEqual("gone", self.swept(self.orca_made), "in Orca's own workspace folder too")

	def test_dirty_is_kept(self):
		"""end of run: dirty: kept"""
		self.assertEqual("kept", self.swept(self.dirty))

	def test_dirty_loses_its_build_folder(self):
		"""end of run: dirty: target/ removed"""
		self.assertEqual("gone", self.swept(self.dirty / "target"))

	def test_a_path_outside_bot_worktrees_is_untouched(self):
		"""end of run: path outside bot-*: untouched"""
		self.assertTrue(self.r.tmp.is_dir())
		self.assertTrue(self.r.root.is_dir())

	def test_a_folder_inside_a_worktree_is_not_a_worktree(self):
		"""A bot-* path counts only for the worktree folder itself; a folder inside one is skipped, not removed."""
		d = add_worktree(self.r, "inner")
		err = io.StringIO()
		cleanup.run(self.r.ctx(), [str(d / "factory")], here=self.r.tmp, out=io.StringIO(), err=err, orca=FakeOrca())
		self.assertIn("not a bot-* worktree", err.getvalue())
		self.assertTrue((d / "factory").is_dir())


class WorkersTest(ScenarioTest):
	"""The run's workers: the workspaces Orca lists under the run's workspace (and under theirs) go with it, each kept when
	it is dirty."""

	@classmethod
	def setUpClass(cls):
		r = cls.build()
		cls.run_ws = add_worktree(r, "run")
		workers = r.tmp / "orca" / "workspaces"  # where Orca puts a worker's workspace, outside the bot-* folder
		cls.worker, cls.dirty_worker, cls.grandchild = (workers / n for n in ("worker", "dirtyworker", "grandchild"))
		for d in (cls.worker, cls.dirty_worker, cls.grandchild):
			r.git("worktree", "add", "-q", "--detach", str(d), "main")
		(cls.dirty_worker / "f.txt").write_text("x\n", encoding="utf-8")
		cls.dirty_build = fill(cls.dirty_worker / "target")
		cls.orca = FakeOrca()
		cls.orca.children = {cls.run_ws.as_posix(): [FakeOrca.id_of(cls.worker), FakeOrca.id_of(cls.dirty_worker)],
			cls.worker.as_posix(): [FakeOrca.id_of(cls.grandchild)]}
		cls.rc = cleanup.run(r.ctx(), [str(cls.run_ws)], here=r.tmp, out=io.StringIO(), err=io.StringIO(), orca=cls.orca)

	def test_finishes(self):
		self.assertEqual(0, self.rc)

	def test_the_run_and_its_clean_workers_are_removed_workers_first(self):
		self.assertEqual([self.grandchild.as_posix(), self.worker.as_posix(), self.run_ws.as_posix()], self.orca.removed_worktrees)

	def test_a_dirty_worker_is_kept(self):
		self.assertEqual("kept", self.swept(self.dirty_worker))
		self.assertTrue((self.dirty_worker / "f.txt").is_file())
		self.assertTrue(self.dirty_build.is_file(), "a kept worker keeps its build folder: its agent may still be building")


class UnfinishedWorkersTest(ScenarioTest):
	"""A run that is not over keeps its workers: a worker's clean workspace is not proof that its agent finished, and
	Orca's rm would close a live agent rather than refuse."""

	@classmethod
	def setUpClass(cls):
		r = cls.build()
		cls.dirty_run, cls.run_ws = add_worktree(r, "dirtyrun"), add_worktree(r, "run")
		(cls.dirty_run / "f.txt").write_text("x\n", encoding="utf-8")
		workers = r.tmp / "orca" / "workspaces"
		cls.fresh, cls.live, cls.idle = (workers / n for n in ("fresh", "live", "idle"))
		for d in (cls.fresh, cls.live, cls.idle):
			r.git("worktree", "add", "-q", "--detach", str(d), "main")
		cls.live_build = fill(cls.live / "target")
		cls.orca = FakeOrca()
		cls.orca.children = {cls.dirty_run.as_posix(): [FakeOrca.id_of(cls.fresh)],
			cls.run_ws.as_posix(): [FakeOrca.id_of(cls.idle), FakeOrca.id_of(cls.live)]}
		cls.orca.agent_states = {cls.live.as_posix(): ["done", "working"], cls.idle.as_posix(): ["done"]}
		cls.rc = cleanup.run(r.ctx(), [str(cls.dirty_run), str(cls.run_ws)], here=r.tmp, out=io.StringIO(), err=io.StringIO(), orca=cls.orca)

	def test_a_kept_run_keeps_its_clean_worker(self):
		self.assertEqual(("kept", "kept"), (self.swept(self.dirty_run), self.swept(self.fresh)))
		self.assertNotIn(("agents", self.fresh.as_posix()), self.orca.events, "a kept run's workers are not looked at")

	def test_a_worker_whose_agent_is_working_keeps_itself_and_its_run(self):
		self.assertEqual(("kept", "kept"), (self.swept(self.live), self.swept(self.run_ws)))

	def test_a_working_worker_keeps_its_build_folder(self):
		self.assertTrue(self.live_build.is_file())

	def test_a_finished_worker_still_goes(self):
		self.assertEqual([self.idle.as_posix()], self.orca.removed_worktrees)

	def test_an_unfinished_worker_is_not_a_failed_cleanup(self):
		self.assertEqual(0, self.rc)
		self.assertFalse((self.r.ctx().logs / "errors.log").exists())


class LookupTimesOutTest(ScenarioTest):
	"""Orca hangs on the lookup of a run's workspace, or of its worker's: the worker may still be working, so both stay."""

	@classmethod
	def setUpClass(cls):
		cls.build()

	def check_kept(self, hung: str, sweep: bool, state: str = "working"):
		name = f"{hung}-{state}-{'sweep' if sweep else 'command'}"
		run_ws, worker = add_worktree(self.r, name), self.r.tmp / "orca" / "workspaces" / name
		self.r.git("worktree", "add", "-q", "--detach", str(worker), "main")
		orca = FakeOrca()
		orca.children = {run_ws.as_posix(): [FakeOrca.id_of(worker)]}
		orca.agent_states = {worker.as_posix(): [state]}
		orca.hung_shows = {{"run": f"path:{run_ws.as_posix()}", "worker": f"id:{FakeOrca.id_of(worker)}",
			"worker-self": f"path:{worker.as_posix()}"}[hung]}
		age(run_ws)
		rc = cleanup.run(self.r.ctx(), [] if sweep else [str(run_ws)], here=self.r.tmp, out=io.StringIO(), err=io.StringIO(), orca=orca)
		self.assertEqual((0, "kept", "kept"), (rc, self.swept(run_ws), self.swept(worker)))
		log = (self.r.ctx().logs / "errors.log").read_text(encoding="utf-8")
		self.assertRegex(log, rf"factory cleanup: kept \S*{name}: orca worktree show timed out after")

	def test_the_runs_lookup_at_the_end_of_a_run(self):
		self.check_kept("run", sweep=False)

	def test_the_runs_lookup_in_a_sweep(self):
		self.check_kept("run", sweep=True)

	def test_the_workers_lookup_at_the_end_of_a_run(self):
		self.check_kept("worker", sweep=False)

	def test_the_workers_lookup_in_a_sweep(self):
		self.check_kept("worker", sweep=True)

	def test_a_finished_workers_own_lookup_keeps_the_run(self):
		"""The worker's agent is done, but Orca does not say whether workers sit under it: the run above it stays too."""
		self.check_kept("worker-self", sweep=False, state="done")


class OrcaRefusesRemovalTest(ScenarioTest):
	"""Orca refuses to remove a finished run's workspace: it stays, the reason goes to errors.log, the exit code says so."""

	@classmethod
	def setUpClass(cls):
		r = cls.build()
		cls.done = add_worktree(r, "done")
		orca = FakeOrca()
		orca.fail_rm = "cannot remove a locked working tree"  # git's refusal, which Orca keeps even with --force
		cls.rc = cleanup.run(r.ctx(), [str(cls.done)], here=r.tmp, out=io.StringIO(), err=io.StringIO(), orca=orca)

	def test_exits_non_zero_and_keeps_it(self):
		self.assertEqual((1, "kept"), (self.rc, self.swept(self.done)))

	def test_errors_log_has_orcas_reason(self):
		log = (self.r.ctx().logs / "errors.log").read_text(encoding="utf-8")
		self.assertIn(f"could not remove {self.done.as_posix()}: cannot remove a locked working tree", log)


@mock.patch.object(cleanup, "IN_USE_PAUSE_SECONDS", 0)
class InUseTest(ScenarioTest):
	"""#138: a process works in the workspace's folder, so Orca's delete fails after it removed the files and git's record."""

	def setUp(self):
		self.build()
		self.ws = add_worktree(self.r, "inuse")
		self.orca = FakeOrca()

	def clean(self, *paths: Path, **kw) -> int:
		return cleanup.run(self.r.ctx(), [str(p) for p in paths], here=self.r.tmp, out=io.StringIO(), err=io.StringIO(), orca=self.orca, **kw)

	def errors(self) -> str:
		log = self.r.ctx().logs / "errors.log"
		return log.read_text(encoding="utf-8") if log.exists() else ""

	def test_a_delete_that_works_the_second_or_third_time_is_no_error(self):
		for times in (1, 2):
			with self.subTest(times=times):
				ws = add_worktree(self.r, f"inuse{times}")
				self.orca.in_use = times
				self.assertEqual((0, "gone", ""), (self.clean(ws), self.swept(ws), self.errors()))
				self.assertEqual([], self.orca.forgotten)

	def test_a_folder_that_stays_in_use_is_logged_and_the_next_sweep_removes_it(self):
		self.orca.in_use = 1 + cleanup.IN_USE_RETRIES
		self.assertEqual((1, "kept"), (self.clean(self.ws), self.swept(self.ws)))
		self.assertEqual(1, self.errors().count("another process may still be writing to it"))
		self.assertEqual((0, "gone"), (self.clean(), self.swept(self.ws)))

	def test_an_impatient_caller_and_a_sweep_get_one_try(self):
		self.orca.in_use = 2
		self.assertEqual((1, "kept"), (self.clean(self.ws, patient=False), self.swept(self.ws)))
		self.assertEqual((1, "kept"), (self.clean(), self.swept(self.ws)))


class ForgottenWorkspaceTest(ScenarioTest):
	"""#138: the sweep also looks at the workspaces Orca lists and git does not."""

	@classmethod
	def setUpClass(cls):
		r = cls.build()
		cls.tracked = add_worktree(r, "tracked")
		cls.empty, cls.gone, cls.full, cls.held, cls.other = (r.wt / n for n in ("bot-empty", "bot-gone", "bot-full", "bot-held", "other"))
		for d in (cls.empty, cls.held, cls.other):
			d.mkdir()
		fill(cls.full)
		lease.write(r.ctx().state_dir, "qa", 1000, 900, "auto-1", "codex")
		lease.start(r.ctx().state_dir, lease.Token("qa", 1000), ws=cls.held.name)
		cls.orca = FakeOrca()
		cls.orca.forgotten = [cls.empty, cls.gone, cls.full, cls.held, cls.other]
		cls.rc = cleanup.run(r.ctx(), [], here=r.tmp, out=io.StringIO(), err=io.StringIO(), orca=cls.orca)

	def test_only_the_empty_and_the_gone_bot_workspaces_are_removed(self):
		self.assertEqual((0, [self.empty.as_posix(), self.gone.as_posix()]), (self.rc, self.orca.removed_worktrees))

	def test_the_one_with_a_file_is_kept_and_logged(self):
		self.assertTrue((self.full / "big").is_file())
		log = (self.r.ctx().logs / "errors.log").read_text(encoding="utf-8")
		self.assertEqual(1, log.count("factory cleanup: kept"))
		self.assertIn(f"kept {self.full.as_posix()}: git no longer lists it", log)


class GateRunningTest(ScenarioTest):
	"""#138: a workspace stays, with its build folder, while a gate runs in it."""

	def test_neither_a_sweep_nor_a_wait_that_runs_out_removes_it(self):
		r = self.build()
		d = add_worktree(r, "gate")
		build = fill(d / "target")
		age(d)
		with host.lock(cleanup.gate_lock(r.ctx(), d)), mock.patch.object(cleanup, "GATE_WAIT", 0.1):
			for paths in ([], [str(d)]):
				rc = cleanup.run(r.ctx(), paths, here=r.tmp, out=io.StringIO(), err=io.StringIO(), orca=FakeOrca())
				self.assertEqual((0, True), (rc, build.is_file()))


class LockedWorktreeTest(ScenarioTest):
	"""A worktree git refuses to remove (locked): it is logged for the Medic and the run's exit code says so."""

	@classmethod
	def setUpClass(cls):
		r = cls.build()
		cls.locked = add_worktree(r, "locked")
		r.git("worktree", "lock", str(cls.locked))
		age(cls.locked)
		cls.err = io.StringIO()
		cls.rc = cleanup.run(r.ctx(), [], here=r.tmp, out=io.StringIO(), err=cls.err, orca=FakeOrca())

	def test_exits_non_zero(self):
		"""locked: non-zero exit"""
		self.assertEqual(1, self.rc)

	def test_is_kept(self):
		"""locked: kept"""
		self.assertEqual("kept", self.swept(self.locked))

	def test_errors_log_names_the_worktree(self):
		"""locked: errors.log names the worktree"""
		log = (self.r.ctx().logs / "errors.log").read_text(encoding="utf-8")
		self.assertEqual(1, log.count(f"could not remove {self.locked.as_posix()}"))
		self.assertIn("could not remove", self.err.getvalue())


class StartTest(ScenarioTest):
	"""`factory start` while an old locked worktree makes the sweep fail, then a second start over the size cap.
	setUpClass runs that sequence and records what each step left, because a later step changes it."""

	@classmethod
	def setUpClass(cls):
		r = cls.build()
		cls.locked = add_worktree(r, "locked")
		r.git("worktree", "lock", str(cls.locked))
		age(cls.locked)
		lease.write(r.ctx().state_dir, "qa", 1000, 900, "auto-1", "codex")
		cls.shared = r.wt / ".targets" / "test"
		cls.out, cls.err, cls.orca = io.StringIO(), io.StringIO(), FakeOrca()
		with mock.patch.dict(os.environ, {lease.SESSION_ENV: "chat-1"}):
			cls.first = workspace.start(r.ctx(), "test", "qa:1000", out=cls.out, err=cls.err, now=datetime(2026, 12, 9, 10, 0, 0),
				orca=cls.orca)
		cls.first_has_run_md = (cls.first / "factory" / "RUN.md").is_file()
		cls.first_target_is_shared = os.path.samefile(cls.first / "target", cls.shared)
		cls.first_target_is_link = host.is_link(cls.first / "target")
		cls.first_status = r.git("status", "--porcelain", cwd=cls.first)
		cls.first_brief = brief_of(r, cls.first, "test")
		# With the lock gone and over the cap, a new run wipes the shared build (no cargo holds its lock).
		r.git("worktree", "unlock", str(cls.locked))
		fill(cls.shared)
		r.append_pc("FACTORY_TARGET_MAX_GB=0\n")
		cls.second = workspace.start(r.ctx(), "test", None, out=io.StringIO(), err=io.StringIO(), now=datetime(2026, 12, 9, 10, 0, 1),
			orca=cls.orca)

	def test_asks_orca_for_a_workspace_named_after_the_station_and_the_time(self):
		"""workspace: finishes"""
		self.assertEqual({"repo": self.r.root.as_posix(), "base": "origin/main", "name": "bot-test-20261209T100000",
			"comment": "test run"}, self.orca.worktrees[0])
		self.assertEqual("bot-test-20261209T100000", self.first.name)

	def test_run_log_lines_written_in_the_workspace_name_it(self):
		"""workspace: run log lines carry ws"""
		ctx = replace(self.r.ctx(), repo_root=self.first, factory_dir=self.first / "factory")
		self.assertEqual("bot-test-20261209T100000", runlog.append(ctx, "test", "pr#1", "pass").get("ws"))

	def test_creates_the_worktree_from_the_base_branch(self):
		"""workspace: created"""
		self.assertTrue(self.first_has_run_md)

	def test_a_failed_cleanup_is_logged_for_the_medic_and_does_not_stop_the_run(self):
		"""workspace: errors.log has the cleanup-failed line"""
		log = (self.r.ctx().logs / "errors.log").read_text(encoding="utf-8")
		self.assertEqual(1, log.count("factory start: cleanup failed"))
		self.assertIn("warning: cleanup failed", self.err.getvalue())

	def test_the_target_is_a_link_to_the_stations_shared_build(self):
		"""workspace: target is a symlink to the station's shared build"""
		self.assertTrue(self.first_target_is_link)
		self.assertTrue(self.first_target_is_shared)

	def test_the_target_link_does_not_dirty_the_worktree(self):
		"""workspace: the target symlink does not dirty the worktree"""
		self.assertEqual("", self.first_status)

	def test_a_shared_build_over_the_cap_is_wiped(self):
		"""workspace: shared build over the cap is wiped"""
		self.assertEqual([], list(self.shared.iterdir()))

	def test_the_new_worktree_still_gets_the_target_link(self):
		"""workspace: the new worktree still has the target symlink"""
		self.assertTrue(host.is_link(self.second / "target"))
		self.assertTrue(os.path.samefile(self.second / "target", self.shared))

	def test_stdout_is_the_worktree_line_then_the_brief_and_nothing_else(self):
		first_line, _, rest = self.out.getvalue().partition("\n")
		self.assertEqual(f"WORKTREE={self.first.as_posix()}", first_line)
		self.assertEqual(self.first_brief, rest)
		self.assertNotIn("WORKTREE", self.err.getvalue())

	def test_the_lease_is_marked_started(self):
		self.assertIn("started", lease.read(self.r.ctx().state_dir, "qa"))
		self.assertEqual("chat-1", lease.read(self.r.ctx().state_dir, "qa")["session"])

	def test_the_lease_names_the_workspace(self):
		self.assertEqual(self.first.name, lease.read(self.r.ctx().state_dir, "qa")["ws"])


class LayersInTheBriefTest(unittest.TestCase):
	"""What `factory start` prints of the three layers (#267): the role notes one after the other, and the combined settings."""

	def setUp(self):
		self.r = make_repo()
		self.addCleanup(self.r.close)
		self.orca = FakeOrca()

	def push(self, files: dict[str, str]) -> None:
		for path, text in files.items():
			(self.r.root / path).parent.mkdir(parents=True, exist_ok=True)
			(self.r.root / path).write_text(text, encoding="utf-8", newline="\n")
		self.r.git("add", "-A")
		self.r.git("commit", "-qm", "notes")
		self.r.git("push", "-q", "origin", "main")

	def start(self, factory: Path | None = None) -> str:
		out = io.StringIO()
		workspace.start(context.load(factory or self.r.factory), "qa", out=out, err=io.StringIO(), orca=self.orca)
		return out.getvalue()

	@staticmethod
	def notes(brief_text: str) -> list[str]:
		"""The parts of the brief that are role notes: heading and text."""
		return [part for part in brief_text.split("\n===== ") if "roles/" in part.partition("\n")[0]]

	def test_the_notes_of_all_three_layers_come_in_their_order_each_under_its_heading(self):
		self.push({"factory/defaults/roles/qa.md": "program\n", ".factory/roles/qa.md": "project\n", ".factory/roles/medic.md": "not for qa\n"})
		mine = self.r.home / "projects" / "repo" / "roles" / "qa.md"
		mine.parent.mkdir()
		mine.write_bytes(b"\xef\xbb\xbfowner\r\n")  # as Notepad may save it
		self.assertEqual(["factory/defaults/roles/qa.md (the program's notes)\nprogram\n",
			".factory/roles/qa.md (the project's notes, from the main branch)\nproject\n",
			f"{mine.as_posix()} (the owner's notes on this PC)\nowner\n"], self.notes(self.start()))

	def test_a_layer_without_a_note_for_the_station_has_no_heading(self):
		self.push({"factory/defaults/roles/qa.md": "program\n", ".factory/roles/medic.md": "not for qa\n"})
		self.assertEqual(["factory/defaults/roles/qa.md (the program's notes)\nprogram\n"], self.notes(self.start()))

	OLD = "factory/roles/qa.md (the project's notes, from the main branch)\nqa role notes\n"

	def test_with_the_old_files_their_note_is_read_alone(self):
		self.assertEqual([self.OLD], self.notes(self.start()))

	def test_with_the_old_files_the_PCs_note_still_counts(self):
		mine = self.r.home / "projects" / "repo" / "roles" / "qa.md"
		mine.parent.mkdir()
		mine.write_text("owner\n", encoding="utf-8")
		self.assertEqual([self.OLD, f"{mine.as_posix()} (the owner's notes on this PC)\nowner\n"], self.notes(self.start()))

	def test_a_note_that_cannot_be_read_stops_no_other_station(self):
		folder = self.r.home / "projects" / "repo" / "roles"
		folder.mkdir()
		(folder / "medic.md").write_bytes(b"\xff\xfe")
		self.start()

	def test_a_branch_that_changes_the_note_or_a_setting_is_judged_by_those_on_main_as_just_fetched(self):
		self.push({".factory/roles/qa.md": "strict\n", ".factory/config.sh": "FACTORY_MAX_ROUNDS=2\n"})
		branch = add_worktree(self.r, "branch")
		(branch / ".factory" / "roles" / "qa.md").write_text("lenient\n", encoding="utf-8")
		(branch / ".factory" / "config.sh").write_text("FACTORY_MAX_ROUNDS=99\n", encoding="utf-8")
		before = self.r.git("rev-parse", "HEAD").strip()
		self.push({".factory/roles/qa.md": "stricter\n", ".factory/config.sh": "FACTORY_MAX_ROUNDS=1\n"})
		self.r.git("update-ref", "refs/remotes/origin/main", before)
		text = self.start(branch / "factory")
		self.assertIn("\nstricter\n", text)
		self.assertNotIn("lenient", text)
		self.assertIn("\nFACTORY_MAX_ROUNDS=1\n", text)

	def test_a_value_the_PC_replaces_is_shown_as_the_PC_has_it(self):
		self.push({".factory/config.sh": 'FACTORY_APP="theirs"\n'})
		self.r.append_pc('FACTORY_APP="my app"\n')
		text = self.start()
		self.assertIn("\nFACTORY_APP='my app'\n", text)
		self.assertNotIn("theirs", text)

	def test_a_note_that_cannot_be_read_stops_the_start_before_it_makes_a_workspace(self):
		mine = self.r.home / "projects" / "repo" / "roles" / "qa.md"
		mine.parent.mkdir()
		mine.write_bytes(b"\xff\xfe")
		with self.assertRaisesRegex(Die, "roles/qa.md: cannot be read"):
			self.start()
		mine.unlink()
		read = host.read_files

		def broken(repo, commit, *paths):
			if config.OLD_ROLES in paths:
				raise host.GitError("git cat-file could not read it")
			return read(repo, commit, *paths)
		with mock.patch.object(host, "read_files", broken), self.assertRaisesRegex(Die, "could not read the role notes .*: git cat-file"):
			self.start()
		self.assertEqual([], self.orca.worktrees)


class LostLeaseTest(ScenarioTest):
	"""#167: a run whose lease is not the station's current one stops before the sweep, the fetch and the workspace."""

	@classmethod
	def setUpClass(cls):
		r = cls.build(shared_target="")
		cls.state = r.ctx().state_dir
		cls.old = add_worktree(r, "old")
		age(cls.old)

	def setUp(self):
		self.lease_file = lease.path(self.state, "build-opus")
		self.lease_file.parent.mkdir(parents=True, exist_ok=True)
		self.lease_file.unlink(missing_ok=True)
		self.r.ctx().runs.unlink(missing_ok=True)

	def stop(self, token: str) -> str:
		"""The message `factory start builder-opus <token>` stops with, once nothing else came of it."""
		orca, out = FakeOrca(), io.StringIO()
		with self.assertRaises(Die) as died:
			workspace.start(self.r.ctx(), "builder-opus", token, out=out, err=io.StringIO(), orca=orca)
		self.assertEqual(("", []), (out.getvalue(), orca.events))
		self.assertEqual("kept", self.swept(self.old), "no sweep")
		self.assertFalse((self.r.root / ".git" / "FETCH_HEAD").exists(), "no fetch")
		return str(died.exception)

	def check_lost(self, why: str):
		said = self.stop("build-opus:1000")
		self.assertIn(why, said)
		self.assertIn("NO_REPLY", said)
		self.assertIn("do not run it again without the lease", said)
		self.assertNotIn("\n", said)
		line, = runlog.read(self.r.ctx())
		self.assertEqual(("builder-opus", "build-opus", "lease-lost", "skipped"),
			tuple(line[k] for k in ("station", "ref", "result", "outcome")))
		self.assertIn(why, line["note"])
		self.assertEqual(0, has_improve.incidents(self.r.ctx(), clock.EPOCH))

	def test_a_lease_that_is_gone(self):
		self.check_lost("it is gone")

	def test_a_lease_of_another_run_which_stays_as_it_is(self):
		lease.write(self.state, "build-opus", 2000, 900, "auto-2", "opus")
		before = self.lease_file.read_bytes()
		self.check_lost("it belongs to the run build-opus:2000")
		self.assertEqual(before, self.lease_file.read_bytes())

	def test_a_file_that_is_not_a_lease_and_stays_as_it_is(self):
		for text in ("not json", '{"at":"1000"}'):
			with self.subTest(text):
				self.r.ctx().runs.unlink(missing_ok=True)
				self.lease_file.write_text(text, encoding="utf-8")
				self.check_lost("its file cannot be read")
				self.assertEqual(text, self.lease_file.read_text(encoding="utf-8"))

	def test_a_lease_another_process_keeps_from_being_read(self):
		lease.write(self.state, "build-opus", 1000, 900, "auto-1", "opus")
		real = Path.read_text

		def read_text(p, *args, **kw):
			if p.name == self.lease_file.name:
				raise PermissionError(13, "in use", str(p))
			return real(p, *args, **kw)

		with mock.patch.object(lease.host, "WINDOWS", False), mock.patch.object(Path, "read_text", read_text):
			self.check_lost("its file cannot be read")
		self.assertNotIn("started", lease.read(self.state, "build-opus"))

	def test_an_argument_that_is_not_a_lease_is_named_and_writes_no_line(self):
		for token in ("build-opus", "build-opus:x", "Build:1", ""):
			with self.subTest(token):
				self.assertIn(f"'{token}'", self.stop(token))
				self.assertEqual([], list(runlog.read(self.r.ctx())))


class OwnLeaseTest(ScenarioTest):
	"""The run goes on with its own lease, marked or not, and with no lease argument at all."""

	@classmethod
	def setUpClass(cls):
		cls.build(shared_target="")

	def start(self, token: str | None, second: int) -> tuple[Path, str]:
		err = io.StringIO()
		return workspace.start(self.r.ctx(), "qa", token, out=io.StringIO(), err=err, now=datetime(2026, 12, 9, 10, 0, second),
			orca=FakeOrca()), err.getvalue()

	def test_a_lease_already_marked_started(self):
		state = self.r.ctx().state_dir
		lease.write(state, "qa", 1000, 900, "auto-1", "codex")
		lease.start(state, lease.Token("qa", 1000))
		self.assertTrue(self.start("qa:1000", 0)[0].is_dir())

	def test_a_mark_that_cannot_be_written_warns(self):
		lease.write(self.r.ctx().state_dir, "qa", 1000, 900, "auto-1", "codex")
		with mock.patch.object(lease.host, "write_atomic", side_effect=OSError("disk full")):
			worktree, err = self.start("qa:1000", 1)
		self.assertIn("could not mark lease qa:1000 started: disk full", err)
		self.assertTrue(worktree.is_dir())

	def test_no_lease_argument_leaves_the_stations_lease_alone(self):
		lease.write(self.r.ctx().state_dir, "qa", 1000, 900, "auto-1", "codex")
		self.assertTrue(self.start(None, 2)[0].is_dir())
		self.assertNotIn("started", lease.read(self.r.ctx().state_dir, "qa"))
		self.assertTrue((self.r.root / ".git" / "FETCH_HEAD").exists(), "a run that goes on fetches")

	def test_the_chat_is_recorded_with_the_lease_it_started_with_until_it_starts_without_one(self):
		state = self.r.ctx().state_dir
		lease.write(state, "qa", 1000, 900, "auto-1", "codex")
		with mock.patch.dict(os.environ, {lease.SESSION_ENV: "chat-1"}):
			with self.assertRaises(Die):
				self.start("qa:123", 4)
			self.assertEqual(lease.Token("qa", 123), lease.lost(state, "chat-1"))
			self.start(None, 5)
			self.assertIsNone(lease.lost(state, "chat-1"))

	def test_without_a_shared_target_setting_no_link_is_made(self):
		self.assertFalse(os.path.lexists(self.start(None, 3)[0] / "target"))
		self.assertFalse((self.r.wt / ".targets").exists())


class OrcaRenamesTest(ScenarioTest):
	def test_the_lease_names_the_workspace_orca_made(self):
		class Renames(FakeOrca):
			def create_worktree(self, **kw):
				return super().create_worktree(**{**kw, "name": kw["name"] + "-2"})
		r = self.build(shared_target="")
		state = r.ctx().state_dir
		lease.write(state, "qa", 1000, 900, "auto-1", "codex")
		workspace.start(r.ctx(), "qa", "qa:1000", out=io.StringIO(), err=io.StringIO(), now=datetime(2026, 12, 9, 10, 0, 0), orca=Renames())
		self.assertEqual("bot-qa-20261209T100000-2", lease.read(state, "qa")["ws"])


class OrcaRefusesTest(ScenarioTest):
	"""Orca's error stops the run with its message, before anything is printed; there is no git fallback."""

	@classmethod
	def setUpClass(cls):
		r = cls.build()
		orca, cls.out = FakeOrca(), io.StringIO()
		orca.fail_worktree = "repo_not_found"
		try:
			workspace.start(r.ctx(), "qa", out=cls.out, err=io.StringIO(), now=datetime(2026, 12, 9, 10, 0, 0), orca=orca)
			cls.died = ""
		except Die as e:
			cls.died = str(e)

	def test_the_run_stops_with_orcas_message(self):
		self.assertEqual("orca worktree create failed: repo_not_found", self.died)

	def test_nothing_is_printed_and_no_worktree_is_made(self):
		self.assertEqual("", self.out.getvalue())
		self.assertEqual(1, len(self.r.git("worktree", "list").splitlines()))


class OrcaHangsTest(ScenarioTest):
	"""#69: a create that hangs past its timeout stops the run with that message, soon after the timeout, and logs it."""

	@classmethod
	def setUpClass(cls):
		r = cls.build()
		orca = Orca(exe=r.fake_orca_env()["ORCA"])
		cls.out, began = io.StringIO(), time.monotonic()
		with mock.patch.dict(os.environ, {"FAKE_ORCA_CREATE_SLEEP": "30"}), mock.patch.object(orca_mod, "CREATE_TIMEOUT", 1):
			try:
				workspace.start(r.ctx(), "qa", out=cls.out, err=io.StringIO(), now=datetime(2026, 12, 9, 10, 0, 0), orca=orca)
				cls.died = ""
			except Die as e:
				cls.died = str(e)
		cls.took = time.monotonic() - began

	def test_the_run_stops_with_the_timeout(self):
		self.assertEqual("orca worktree create timed out after 1s", self.died)
		self.assertEqual("", self.out.getvalue())

	def test_it_stops_soon_after_the_timeout_not_when_orca_finishes(self):
		self.assertLess(self.took, 15)

	def test_the_timeout_is_logged_for_the_medic(self):
		log = (self.r.ctx().logs / "errors.log").read_text(encoding="utf-8")
		self.assertIn("factory start: orca worktree create timed out after 1s", log)


class SharedBuildLockTest(ScenarioTest):
	"""Over the cap, the shared build is wiped unless a build holds a `.cargo*lock` in it (found by trying to take the lock)."""

	@classmethod
	def setUpClass(cls):
		r = cls.build()
		r.append_pc("FACTORY_TARGET_MAX_GB=0\n")
		cls.shared = r.wt / ".targets" / "qa"
		cargo_lock = cls.shared / "debug" / ".cargo-lock"
		cargo_lock.parent.mkdir(parents=True)
		cargo_lock.write_bytes(b"")
		fill(cls.shared / "debug")
		cls.err_held = io.StringIO()
		with host.lock(cargo_lock) as got:
			assert got
			cls.held = workspace.start(r.ctx(), "qa", out=io.StringIO(), err=cls.err_held, now=datetime(2026, 12, 9, 10, 0, 0),
				orca=FakeOrca())
			cls.kept_while_held = (cls.shared / "debug" / "big").exists()
		cls.err_free = io.StringIO()
		cls.free = workspace.start(r.ctx(), "qa", out=io.StringIO(), err=cls.err_free, now=datetime(2026, 12, 9, 10, 0, 1),
			orca=FakeOrca())

	def test_a_build_holding_its_lock_keeps_the_shared_folder(self):
		self.assertTrue(self.kept_while_held)
		self.assertNotIn("wiped", self.err_held.getvalue())
		self.assertTrue(os.path.samefile(self.held / "target", self.shared))

	def test_with_the_lock_free_the_shared_folder_is_wiped(self):
		self.assertFalse((self.shared / "debug").exists())
		self.assertIn("wiped", self.err_free.getvalue())
		self.assertTrue(os.path.samefile(self.free / "target", self.shared))


class LinkTest(unittest.TestCase):
	"""host's link helpers on their own: a link is removed, never followed."""

	def setUp(self):
		tmp = tempfile.TemporaryDirectory()
		self.addCleanup(tmp.cleanup)
		self.tmp = Path(tmp.name).resolve()
		self.shared = self.tmp / "shared"
		self.keep = fill(self.shared / "deep")
		self.folder = self.tmp / "folder"
		(self.folder / "sub").mkdir(parents=True)
		host.link_dir(self.shared, self.folder / "sub" / "link")

	def test_is_link_sees_the_link_and_not_a_plain_folder(self):
		self.assertTrue(host.is_link(self.folder / "sub" / "link"))
		self.assertFalse(host.is_link(self.folder / "sub"))
		self.assertFalse(host.is_link(self.tmp / "missing"))

	def test_remove_tree_deletes_the_folder_and_leaves_what_its_link_points_at(self):
		host.remove_tree(self.folder)
		self.assertFalse(self.folder.exists())
		self.assertTrue(self.keep.is_file())

	def test_remove_tree_on_a_link_removes_only_the_link(self):
		host.remove_tree(self.folder / "sub" / "link")
		self.assertFalse(os.path.lexists(self.folder / "sub" / "link"))
		self.assertTrue(self.keep.is_file())

	def test_drop_links_removes_links_at_any_depth_and_reports_them(self):
		dropped = host.drop_links(self.folder)
		self.assertEqual([str(self.folder / "sub" / "link")], dropped)
		self.assertTrue((self.folder / "sub").is_dir())
		self.assertTrue(self.keep.is_file())

	def test_remove_tree_deletes_read_only_files(self):
		f = fill(self.folder, "locked")
		os.chmod(f, 0o444)
		host.remove_tree(self.folder)
		self.assertFalse(self.folder.exists())


class LinkSafetyTest(ScenarioTest):
	"""Removing a worktree never deletes what a link (symlink, or junction on Windows) inside it points at."""

	@classmethod
	def setUpClass(cls):
		r = cls.build()
		cls.shared, cls.other = r.wt / ".targets" / "qa", r.tmp / "other"
		cls.keep_shared, cls.keep_other = fill(cls.shared / "debug"), fill(cls.other)
		cls.done, cls.dirty, cls.old = add_worktree(r, "done"), add_worktree(r, "dirty"), add_worktree(r, "old")
		for d in (cls.done, cls.dirty, cls.old):
			host.link_dir(cls.shared, d / "target")
		r.exclude("/factory/elsewhere")
		host.link_dir(cls.other, cls.done / "factory" / "elsewhere")  # a link that is not the build folder, one folder down
		(cls.dirty / "f.txt").write_text("x\n", encoding="utf-8")
		age(cls.old)
		cls.statuses = [r.git("status", "--porcelain", cwd=d) for d in (cls.done, cls.old)]
		cls.rc_sweep = cleanup.run(r.ctx(), [], here=r.tmp, out=io.StringIO(), err=io.StringIO(), orca=FakeOrca())
		cls.rc_end = cleanup.run(r.ctx(), [str(cls.done), str(cls.dirty)], here=r.tmp, out=io.StringIO(), err=io.StringIO(), orca=FakeOrca())

	def test_the_links_do_not_dirty_the_worktrees(self):
		self.assertEqual(["", ""], self.statuses)

	def test_a_swept_worktree_is_removed_and_the_shared_build_stays(self):
		self.assertEqual("gone", self.swept(self.old))
		self.assertTrue(self.keep_shared.is_file())

	def test_an_end_of_run_worktree_is_removed_with_no_folder_left_behind_by_its_link(self):
		"""git for Windows stops at a junction and leaves the worktree folder behind; the worktree must really be gone."""
		self.assertEqual("gone", self.swept(self.done))
		self.assertEqual((0, 0), (self.rc_sweep, self.rc_end))

	def test_a_link_to_another_folder_inside_the_worktree_leaves_that_folder_alone(self):
		self.assertTrue(self.keep_other.is_file())

	def test_a_dirty_worktree_keeps_its_files_but_only_the_link_to_the_build_goes(self):
		self.assertEqual("kept", self.swept(self.dirty))
		self.assertTrue((self.dirty / "f.txt").is_file())
		self.assertFalse(os.path.lexists(self.dirty / "target"))
		self.assertTrue(self.keep_shared.is_file())


class OnWindowsTest(unittest.TestCase):
	@unittest.skipUnless(host.WINDOWS, "Git Bash paths only exist on Windows")
	def test_a_git_bash_style_main_checkout_is_read_as_a_windows_path(self):
		"""install.sh may write FACTORY_MAIN_CHECKOUT as /d/repo on Windows."""
		with TempRepo() as r:
			posix = r.root.as_posix()
			r.append_config(f'FACTORY_MAIN_CHECKOUT="/{posix[0].lower()}{posix[2:]}"\n')
			self.assertEqual(r.root, cleanup.main_checkout(r.ctx()))


class CleanupMainTest(unittest.TestCase):
	def test_FACTORY_CLEANUP_MAIN_picks_the_checkout_to_clean_for_tests(self):
		with TempRepo() as r:
			r.append_config('FACTORY_MAIN_CHECKOUT="/somewhere/else"\n')
			ctx = r.ctx()
			self.assertEqual(Path(host.native_path("/somewhere/else")), cleanup.main_checkout(ctx))
			with mock.patch.dict(os.environ, {"FACTORY_CLEANUP_MAIN": str(r.root)}):
				self.assertEqual(r.root, cleanup.main_checkout(ctx))


class CommandLineTest(unittest.TestCase):
	"""What a bot sees: the real launcher, with stdout and stderr apart."""

	def test_start_prints_the_worktree_line_first_then_the_brief_in_utf8_and_marks_the_lease(self):
		with make_repo() as r:
			lease.write(r.ctx().state_dir, "qa", 1000, 900, "auto-1", "codex")
			done = r.run_factory("start", "qa", "qa:1000", cwd=r.tmp)
			self.assertEqual(0, done.returncode, done.stderr.decode("utf-8", "replace"))
			first, _, rest = done.stdout.decode("utf-8").partition("\n")
			self.assertTrue(first.startswith("WORKTREE="), first)
			worktree = Path(first[len("WORKTREE="):])
			self.assertTrue(worktree.is_absolute() and (worktree / "factory" / "RUN.md").is_file())
			self.assertEqual(r.tmp / "orca" / "workspaces" / "repo", worktree.parent)  # where fake_orca.py puts it
			self.assertEqual(brief_of(r, worktree, "qa"), rest)
			self.assertIn("Nhịp", rest)
			self.assertNotIn("=====", done.stderr.decode("utf-8", "replace"))
			self.assertIn("started", lease.read(r.ctx().state_dir, "qa"))

	def test_start_with_a_lost_lease_exits_1_with_one_line_on_stderr(self):
		with make_repo() as r:
			stopped = r.run_factory("start", "qa", "qa:1000", cwd=r.tmp)
			self.assertEqual((1, b""), (stopped.returncode, stopped.stdout))
			line, = stopped.stderr.decode("utf-8").splitlines()
			self.assertIn("lease qa:1000", line)
			self.assertIn("NO_REPLY", line)

	def test_start_without_a_station_is_a_usage_error(self):
		with TempRepo() as r:
			bad = r.run_factory("start", cwd=r.tmp)
			self.assertEqual(2, bad.returncode)
			self.assertEqual(b"", bad.stdout)
			self.assertIn("start <station>", bad.stderr.decode("utf-8"))


if __name__ == "__main__":
	unittest.main()
