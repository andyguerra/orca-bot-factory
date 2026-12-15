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

from factory import brief, cleanup, host, lease, runlog, workspace
from factory.config import Config
from factory.errors import Die
from factorytest import TempRepo
from fake_orca import make_worktree
from fakes import FakeOrca

RUN_MD = "# Run\nOne command. Nhịp dispatches it.\n"
RUN_LINE_MD = "# Line\nline notes\n"
CONFIG_SH = 'FACTORY_BASE="main"\n'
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
	r.append_config(f'FACTORY_SHARED_TARGET="{shared_target}"\n')
	return r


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

	def test_a_code_station_gets_its_sections_and_agents_md(self):
		want = ("===== factory/RUN.md\n" + RUN_MD + "\n===== factory/RUN-line.md\n" + RUN_LINE_MD + "\n===== factory/config.sh\n" + CONFIG_SH
			+ "\n===== factory/PLAYBOOK.md (only the sections of station builder-opus)\n"
			"## Stages\nstages text\n\n## Builder\nbuilder text\n### Sub heading stays inside Builder\nmore builder text\n\n"
			"\n===== AGENTS.md\nagents rules\n" + TEAM_RULES)
		self.assertEqual(want, brief.build(self.factory, "builder-opus"))

	def test_a_station_that_does_not_change_code_skips_agents_md_and_gets_its_role_notes(self):
		want = ("===== factory/RUN.md\n" + RUN_MD + "\n===== factory/RUN-line.md\n" + RUN_LINE_MD + "\n===== factory/config.sh\n" + CONFIG_SH
			+ "\n===== factory/roles/qa.md\nqa role notes\n"
			"\n===== factory/PLAYBOOK.md (only the sections of station qa)\n## Stages\nstages text\n\n## QA\nqa text\n\n"
			f"\n(This station does not change code, so AGENTS.md is not printed; read {self.root.as_posix()}/AGENTS.md if needed.)\n"
			+ TEAM_RULES)
		self.assertEqual(want, brief.build(self.factory, "qa"))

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
		out = brief.build(self.factory, "qa")
		self.assertIn("## Stages\nstages text\n", out)
		self.assertNotIn("## QA", out)
		self.assertIn("===== AGENTS.md\nagents rules\n", out)

	def test_the_optional_files_are_left_out_when_missing(self):
		(self.factory / "RUN-line.md").unlink()
		(self.root / "AGENTS.md").unlink()
		out = brief.build(self.factory, "builder-opus")
		self.assertNotIn("RUN-line.md", out)
		self.assertNotIn("factory/roles/", out)
		self.assertIn("\n(No AGENTS.md at the repo root.)\n", out)

	def test_sections_stop_at_the_next_heading_and_skip_the_text_before_the_first(self):
		self.assertEqual("## Stages\nstages text\n\n", brief.sections(PLAYBOOK_MD, "^## Stages"))
		self.assertEqual("## B\nx\n", brief.sections("pre\n## A\na\n## B\nx", "B"), "a last line without a newline still gets one")

	def test_a_file_without_a_final_newline_does_not_run_into_the_next_heading(self):
		(self.factory / "config.sh").write_text("A=1", encoding="utf-8")
		self.assertIn("===== factory/config.sh\nA=1\n===== factory/roles/qa.md\n", brief.build(self.factory, "qa"))

	def test_a_factory_folder_missing_RUN_md_is_refused_and_says_so(self):
		(self.factory / "RUN.md").unlink()
		with self.assertRaisesRegex(Die, "RUN.md not found"):
			brief.build(self.factory, "qa")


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
		r.append_config('FACTORY_WT_MAX_AGE_HOURS="12"\n')
		cleanup.run(r.ctx(), [], here=self.dirs["current"], out=io.StringIO(), err=io.StringIO(), orca=FakeOrca())
		self.assertEqual("kept", self.swept(d))
		r.append_config('FACTORY_WT_MAX_AGE_HOURS="5"\n')
		cleanup.run(r.ctx(), [], here=self.dirs["current"], out=io.StringIO(), err=io.StringIO(), orca=FakeOrca())
		self.assertEqual("gone", self.swept(d))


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


class HelperWorkspacesTest(ScenarioTest):
	"""The end of a run also removes the other finished, clean, pushed workspaces its bot made (#86); another run of the
	same bot, what is under it, and what another bot or the owner holds stay. A removed helper with no commits is logged."""

	@classmethod
	def setUpClass(cls):
		r = cls.build()
		cls.run_ws, cls.other_run = add_worktree(r, "builder-opus-20261215T140000"), add_worktree(r, "builder-sonnet-20261215T140500")
		ws = r.tmp / "orca" / "workspaces"
		names = ("reader", "writer", "dirty", "busy", "theirs", "handed", "under", "here")
		cls.reader, cls.writer, cls.dirty, cls.busy, cls.theirs, cls.handed, cls.under, cls.here = (ws / n for n in names)
		for d in (cls.reader, cls.writer, cls.dirty, cls.busy, cls.theirs, cls.handed, cls.under, cls.here):
			r.git("worktree", "add", "-q", "--detach", str(d), "main")
		r.git("commit", "-q", "--allow-empty", "-m", "helper work", cwd=cls.writer)
		r.git("push", "-q", "origin", "HEAD:refs/heads/writer", cwd=cls.writer)
		(cls.dirty / "f.txt").write_text("x\n", encoding="utf-8")
		cls.orca = FakeOrca()
		mine = {"botId": "bot-a", "how": "created"}
		cls.orca.owners = {d.as_posix(): mine for d in (cls.run_ws, cls.other_run, cls.reader, cls.writer, cls.dirty,
			cls.busy, cls.under, cls.here)}
		cls.orca.owners[cls.theirs.as_posix()] = {"botId": "bot-b", "how": "created"}
		cls.orca.owners[cls.handed.as_posix()] = {"botId": "bot-a", "how": "handed-over"}
		cls.orca.children = {cls.other_run.as_posix(): [FakeOrca.id_of(cls.under)]}
		cls.orca.agent_states = {cls.busy.as_posix(): ["working"], cls.reader.as_posix(): ["done"]}
		bots = r.tmp / "bots"
		(bots / "dinesh").mkdir(parents=True)
		(bots / "dinesh" / "bot.json").write_text('{"id": "bot-a", "name": "Dinesh"}', encoding="utf-8")
		cls.rc = cleanup.run(r.ctx(), [str(cls.run_ws)], here=cls.here, out=io.StringIO(), err=io.StringIO(), orca=cls.orca,
			bots=bots)

	def test_finishes(self):
		self.assertEqual(0, self.rc)

	def test_the_run_and_its_bots_finished_helpers_are_removed(self):
		self.assertEqual([self.run_ws.as_posix(), self.reader.as_posix(), self.writer.as_posix()], self.orca.removed_worktrees)

	def test_another_run_of_the_same_bot_and_what_is_under_it_stay(self):
		self.assertEqual(("kept", "kept"), (self.swept(self.other_run), self.swept(self.under)))

	def test_a_dirty_or_busy_helper_stays(self):
		self.assertEqual(("kept", "kept"), (self.swept(self.dirty), self.swept(self.busy)))

	def test_another_bots_and_a_handed_over_workspace_stay(self):
		self.assertEqual(("kept", "kept"), (self.swept(self.theirs), self.swept(self.handed)))

	def test_the_workspace_the_cleanup_runs_in_stays(self):
		self.assertEqual("kept", self.swept(self.here))

	def test_a_removed_helper_with_no_commits_is_logged(self):
		got = [l for l in runlog.read(self.r.ctx()) if l["result"] == "helper-workspace"]
		self.assertEqual([("builder-opus", "reader")], [(l["station"], l["ref"]) for l in got])
		self.assertIn(f"Dinesh made workspace {self.reader.as_posix()}", got[0]["note"])


class HelperWorkspacesUnknownTest(ScenarioTest):
	"""When Orca does not list the repo's workspaces, the run still goes and nothing else is touched."""

	@classmethod
	def setUpClass(cls):
		r = cls.build()
		cls.run_ws = add_worktree(r, "run")
		cls.helper = r.tmp / "orca" / "workspaces" / "helper"
		r.git("worktree", "add", "-q", "--detach", str(cls.helper), "main")
		cls.orca = FakeOrca()
		cls.orca.owners = {d.as_posix(): {"botId": "bot-a", "how": "created"} for d in (cls.run_ws, cls.helper)}
		cls.orca.fail_list = True
		cls.rc = cleanup.run(r.ctx(), [str(cls.run_ws)], here=r.tmp, out=io.StringIO(), err=io.StringIO(), orca=cls.orca)

	def test_the_run_goes_and_the_helper_stays(self):
		self.assertEqual((0, "gone", "kept"), (self.rc, self.swept(self.run_ws), self.swept(self.helper)))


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
		cls.first = workspace.start(r.ctx(), "test", "qa:1000", out=cls.out, err=cls.err, now=datetime(2026, 12, 9, 10, 0, 0),
			orca=cls.orca)
		cls.first_has_run_md = (cls.first / "factory" / "RUN.md").is_file()
		cls.first_target_is_shared = os.path.samefile(cls.first / "target", cls.shared)
		cls.first_target_is_link = host.is_link(cls.first / "target")
		cls.first_status = r.git("status", "--porcelain", cwd=cls.first)
		cls.first_brief = brief.build(cls.first / "factory", "test")
		# With the lock gone and over the cap, a new run wipes the shared build (no cargo holds its lock).
		r.git("worktree", "unlock", str(cls.locked))
		fill(cls.shared)
		r.append_config("FACTORY_TARGET_MAX_GB=0\n")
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


class LeaseStartTest(ScenarioTest):
	"""The token on the command line: a foreign <at> changes nothing, a malformed one warns, and the run goes on either way."""

	@classmethod
	def setUpClass(cls):
		r = cls.build(shared_target="")
		lease.write(r.ctx().state_dir, "qa", 1000, 900, "auto-1", "codex")
		cls.err = io.StringIO()
		workspace.start(r.ctx(), "qa", "qa:123", out=io.StringIO(), err=cls.err, now=datetime(2026, 12, 9, 10, 0, 0),
			orca=FakeOrca())
		cls.after_foreign = lease.read(r.ctx().state_dir, "qa")
		cls.bad_err = io.StringIO()
		cls.bad_worktree = workspace.start(r.ctx(), "qa", "qa", out=io.StringIO(), err=cls.bad_err, now=datetime(2026, 12, 9, 10, 0, 1),
			orca=FakeOrca())

	def test_a_foreign_at_leaves_the_lease_untouched(self):
		self.assertNotIn("started", self.after_foreign)
		self.assertEqual("", self.err.getvalue().strip())

	def test_a_malformed_token_warns_and_the_run_goes_on(self):
		self.assertIn("could not mark lease qa started", self.bad_err.getvalue())
		self.assertTrue(self.bad_worktree.is_dir())

	def test_without_a_shared_target_setting_no_link_is_made(self):
		self.assertFalse(os.path.lexists(self.bad_worktree / "target"))
		self.assertFalse((self.r.wt / ".targets").exists())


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


class SharedBuildLockTest(ScenarioTest):
	"""Over the cap, the shared build is wiped unless a build holds a `.cargo*lock` in it (found by trying to take the lock)."""

	@classmethod
	def setUpClass(cls):
		r = cls.build()
		r.append_config("FACTORY_TARGET_MAX_GB=0\n")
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
			override = Config.load(r.factory, {"FACTORY_CLEANUP_MAIN": str(r.root)})
			self.assertEqual(r.root, cleanup.main_checkout(replace(ctx, cfg=override)))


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
			self.assertEqual(brief.build(worktree / "factory", "qa"), rest)
			self.assertIn("Nhịp", rest)
			self.assertNotIn("=====", done.stderr.decode("utf-8", "replace"))
			self.assertIn("started", lease.read(r.ctx().state_dir, "qa"))

	def test_start_without_a_station_is_a_usage_error(self):
		with TempRepo() as r:
			bad = r.run_factory("start", cwd=r.tmp)
			self.assertEqual(2, bad.returncode)
			self.assertEqual(b"", bad.stdout)
			self.assertIn("start <station>", bad.stderr.decode("utf-8"))


if __name__ == "__main__":
	unittest.main()
