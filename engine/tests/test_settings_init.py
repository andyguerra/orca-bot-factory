"""factory settings init (#268): the owner's folder for a new project, and the move of one with the old files, where every value
and station stays the same or nothing is written."""
from __future__ import annotations

import contextlib
import io
import re
import unittest
from pathlib import Path
from unittest import mock

from factory import config, context, host, settings, stations
from factory.cli import FACTORY_DIR
from factory.errors import Die
from factorytest import TempRepo

ROWS = ("qa\tBig Head\tMy QA\topus:opus\thigh\t20,50 8-23 * * *\t99\tfactory next-pr qa\tqa\t-\n"
	"# my own remark\n"
	"mine\tLaurie\tOnly here\topus:opus\tlow\t0 9 * * *\t10\t-\tshipper\tsomething\n")
OLD = '''FACTORY_PROJECT_TITLE="Acme · Factory"
FACTORY_MAX_ROUNDS=1
FACTORY_RUN_APP='DATA="$FACTORY_QA_DIR/data" ./run.sh'
FACTORY_RELEASE="./it's.sh $FACTORY_BASE"
FACTORY_APP="$FACTORY_MAIN_CHECKOUT/app.exe"
FACTORY_LEASE_TTL=""
FACTORY_WIP_HAIKU=2
FACTORY_TZ="Europe/Madrid"
FACTORY_RETIRED=1
'''


class InitTest(unittest.TestCase):
	def setUp(self):
		self.r = TempRepo("app")
		self.addCleanup(self.r.close)
		self.entry = self.r.home / "projects" / "app"

	def init(self) -> str:
		out = io.StringIO()
		with contextlib.redirect_stdout(out):
			self.assertEqual(0, settings.run(self.r.factory, ["init"]))
		return out.getvalue()

	def refused(self, why: str) -> None:
		with self.assertRaisesRegex(Die, why):
			self.init()
		self.assertEqual([], list(self.r.home.glob("projects/*")))

	def push(self, message: str) -> None:
		self.r.git("add", "-A")
		self.r.git("commit", "-qm", message)
		self.r.git("push", "-q", "origin", "main")

	def new(self, url: str = "https://github.com/acme/app.git") -> None:
		for name in ("config.sh", "stations.tsv"):
			(self.r.factory / name).unlink()
		self.r.git("remote", "add", "origin", url)

	def old(self, text: str = OLD, rows: str = ROWS) -> None:
		"""A project with the old files on its main branch."""
		self.r.append_config(text)
		(self.r.factory / "stations.tsv").write_text(rows, encoding="utf-8", newline="\n")
		(self.r.factory / "project.env").write_text("FACTORY_PROJECT_ID=PVT_x\nFACTORY_OPT_IDEA=98236657\n", encoding="utf-8")
		roles = self.r.factory / "roles"
		roles.mkdir(exist_ok=True)
		(roles / "qa.md").write_bytes((self.r.factory / "defaults" / "roles" / "qa.md").read_bytes())
		(roles / "medic.md").write_text("ours\n", encoding="utf-8", newline="\n")
		self.r.publish()

	def state(self) -> tuple[dict[str, str], list[stations.Station]]:
		ctx = self.r.ctx()
		names = [*ctx.cfg.catalog.named, "FACTORY_WIP_HAIKU", "FACTORY_OPT_IDEA"]
		return {n: ctx.cfg.get(n) for n in names}, ctx.stations().stations

	def test_a_new_project_gets_its_addresses_from_git_and_the_programs_stations(self):
		self.new()
		self.r.git("update-ref", "refs/remotes/origin/trunk", "refs/remotes/origin/main")
		self.r.git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/trunk")
		self.init()
		cfg = self.r.ctx().cfg
		self.assertEqual(["acme/app", "acme", "trunk", self.r.root.as_posix()], [cfg.get(n) for n in config.ADDRESSES])
		program = FACTORY_DIR / "defaults" / "stations.tsv"
		self.assertEqual(stations.load(program, program).stations, self.r.ctx().stations().stations)
		self.assertRegex((self.entry / "stations.tsv").read_text(encoding="utf-8"), r"(?m)^qa\tBig Head\t=\t[^=\t]+\t[^=\t]+\t[^=\t]+\t=\t=\t=\t=$")

	def test_the_repository_is_read_from_each_form_of_a_GitHub_remote(self):
		self.new()
		for url in ("git@github.com:acme/my.app.git", "ssh://git@github.com/acme/my.app", "git@github-work:acme/my.app.git", "https://me@github.com/acme/my.app/"):
			with self.subTest(url):
				self.r.git("remote", "set-url", "origin", url)
				self.init()
				self.assertEqual("acme/my.app", self.r.ctx().cfg.get("FACTORY_REPO"))
				host.remove_tree(self.entry)

	def test_without_a_GitHub_remote_nothing_is_written(self):
		self.new("D:/github/acme/app.git")
		self.refused("nothing written: the remote `origin` is not a GitHub repository")

	def test_an_entry_that_is_there_is_named_and_not_changed(self):
		entry = self.r.add_entry("other name", config="FACTORY_TZ=UTC\n")
		self.assertIn(f"nothing changed: {entry.as_posix()}", self.init())
		self.assertEqual(["config.sh", "path"], sorted(p.name for p in entry.iterdir()))
		self.assertEqual([entry], list(self.r.home.glob("projects/*")))

	def test_the_move_keeps_every_value_and_station_before_and_after_its_pull_request(self):
		self.old()
		before = self.state()
		self.assertEqual("./it's.sh main", before[0]["FACTORY_RELEASE"])
		printed = self.init()
		self.assertEqual(before, self.state())
		mine = (self.entry / "config.sh").read_text(encoding="utf-8")
		self.assertCountEqual(["FACTORY_REPO", "FACTORY_OWNER", "FACTORY_BASE", "FACTORY_WIP_HAIKU", "FACTORY_TZ", "FACTORY_APP"], re.findall(r"(?m)^(\w+)=", mine))
		self.assertEqual(ROWS.replace("\tfactory next-pr qa\tqa\t-", "\t=\t=\t="), (self.entry / "stations.tsv").read_text(encoding="utf-8").split("\ttask\n", 1)[1])
		self.assertIn("FACTORY_RETIRED (factory/config.sh:", printed)

		files = dict(re.findall(r"(?ms)^===== (\S+)\n(.*?)(?=^=====|^Your settings)", printed))
		self.assertEqual([".factory/config.sh", ".factory/project.env", ".factory/roles/medic.md"], list(files))
		self.assertCountEqual(["FACTORY_PROJECT_TITLE", "FACTORY_RUN_APP", "FACTORY_RELEASE", "FACTORY_LEASE_TTL"], re.findall(r"(?m)^(\w+)=", files[".factory/config.sh"]))
		self.assertIn('FACTORY_RELEASE="./it\'s.sh $FACTORY_BASE"\n', files[".factory/config.sh"])
		self.assertNotIn(self.r.root.as_posix(), printed.split("Your settings")[0])
		for path, text in files.items():
			(self.r.root / path).parent.mkdir(parents=True, exist_ok=True)
			(self.r.root / path).write_text(text, encoding="utf-8", newline="\n")
		self.r.git("rm", "-rqf", "factory/config.sh", "factory/stations.tsv", "factory/project.env", "factory/roles")
		self.push("move")
		self.assertEqual(before, self.state())
		s = self.r.settings()
		self.assertEqual([], [*s.left_over, *(name for x in s.layers for name in (*x.unknown, *x.ignored))])
		self.assertEqual([], settings.check(self.entry / "config.sh", self.r.factory))

	def test_a_checkout_without_the_old_files_that_are_still_on_the_main_branch_is_refused(self):
		self.old()
		self.r.git("remote", "set-url", "origin", "https://github.com/acme/app.git")
		self.r.git("rm", "-qf", "factory/config.sh", "factory/stations.tsv")
		self.refused("nothing written: origin/main still has factory/config.sh, this checkout does not")

	def test_an_old_table_without_the_old_config_is_not_replaced_by_the_programs(self):
		self.new()
		(self.r.factory / "stations.tsv").write_text(ROWS, encoding="utf-8")
		self.refused("nothing written: factory/stations.tsv is there, but factory/config.sh is not")

	def test_after_the_merge_a_PC_that_never_moved_is_told_which_of_its_lines_stopped_counting(self):
		self.old()
		(self.r.root / ".factory").mkdir()
		(self.r.root / ".factory" / "config.sh").write_text("FACTORY_MAX_ROUNDS=2\n", encoding="utf-8")
		self.push("moved elsewhere")
		before = self.state()
		printed = self.init()
		self.assertEqual(before, self.state())
		self.assertRegex(printed, r'stopped counting(?s:.*)\nFACTORY_TZ="Europe/Madrid"\n')
		self.assertIn('\nFACTORY_WIP_HAIKU="2"\n', printed)
		self.assertNotIn("=====", printed)

	def test_old_files_that_were_never_committed_are_moved_too(self):
		self.r.exclude("/factory/config.sh")
		self.r.exclude("/factory/project.env")
		self.old()
		self.assertEqual("Acme · Factory", self.r.ctx().cfg.get("FACTORY_PROJECT_TITLE"))
		self.assertIn('FACTORY_PROJECT_TITLE="Acme · Factory"', self.init())

	def test_a_value_that_cannot_be_carried_over_is_named_and_nothing_is_written(self):
		for line, why in (('FACTORY_LINE="other"\n', "FACTORY_LINE: 'other' before, 'dev' after"), ('FACTORY_MAIN_CHECKOUT="/gone"\n', "FACTORY_MAIN_CHECKOUT: '/gone' before"),
			("FACTORY_APP='say \"hi\"'\nFACTORY_APP=\"$FACTORY_APP it's\"\n", "the value of FACTORY_APP cannot be written as one line")):
			with self.subTest(line):
				with TempRepo("app") as self.r:
					self.old()
					self.r.append_config(line)
					self.push("odd")
					self.refused(why)

	def test_a_rule_the_PC_may_not_set_is_not_moved_there(self):
		self.old(f'FACTORY_PROTECTED_PATHS="{self.r.root.as_posix()}/test.sh"\n')
		self.refused("nothing written: these would not stay the same: FACTORY_PROTECTED_PATHS: ")

	def test_a_broken_old_file_is_named_with_its_line_and_nothing_is_written(self):
		self.old("oops\n")
		n = (self.r.factory / "config.sh").read_text(encoding="utf-8").splitlines().index("oops") + 1
		self.refused(rf"nothing written: origin/main factory/config\.sh:{n}: not KEY=value")

	def test_a_broken_old_table_is_named_with_its_line_and_nothing_is_written(self):
		self.old(rows=ROWS + "short\trow\n")
		self.refused(r"nothing written: .*factory/stations\.tsv:4: a station row needs")

	def test_the_move_takes_the_main_branch_as_it_is_now_not_as_last_fetched(self):
		self.old()
		stale = self.r.git("rev-parse", "HEAD").strip()
		self.r.append_config('FACTORY_APP="newer"\n')
		self.push("newer")
		self.r.git("update-ref", "refs/remotes/origin/main", stale)
		self.assertIn('FACTORY_APP="newer"', self.init())

	def test_an_init_stopped_halfway_leaves_nothing_a_command_uses_and_can_run_again(self):
		self.old()
		write = host.write_atomic

		def stop(path: Path, text: str) -> None:
			if path.name == "path":
				raise KeyboardInterrupt
			write(path, text)
		before = self.state()
		with mock.patch.object(host, "write_atomic", stop), self.assertRaises(KeyboardInterrupt):
			self.init()
		self.assertIsNone(self.r.settings().entry)
		self.assertEqual(before, self.state())
		self.init()
		self.assertEqual(self.entry, self.r.settings().entry)

	def test_another_project_of_the_same_name_keeps_its_folder(self):
		self.new()
		other = self.r.tmp / "elsewhere" / "app"
		other.mkdir(parents=True)
		self.r.add_entry("app", path=other)
		self.init()
		self.assertEqual(self.r.home / "projects" / "app-2", self.r.settings().entry)

	def test_a_project_that_was_moved_does_not_get_a_second_entry(self):
		self.new()
		self.r.add_entry("app", path=self.r.tmp / "gone" / "app")
		with self.assertRaisesRegex(Die, "names a folder that is gone"):
			self.init()
		self.assertEqual([self.entry], list(self.r.home.glob("projects/*")))


class NewProjectTest(unittest.TestCase):
	"""What the loader makes of a project that never had the old files."""

	def test_its_folder_in_the_checkout_counts_until_the_factory_is_on_the_main_branch(self):
		with TempRepo() as r:
			for name in ("config.sh", "stations.tsv"):
				(r.factory / name).unlink()
			r.add_entry(config='FACTORY_REPO="acme/app"\nFACTORY_OWNER="acme"\nFACTORY_BASE="main"\n')
			own = r.root / ".factory" / "config.sh"
			own.parent.mkdir()
			own.write_text('FACTORY_APP="mine"\nFACTORY_TZ="Asia/Tokyo"\n', encoding="utf-8")
			self.assertEqual(["mine", "UTC"], [r.ctx().cfg.get(f"FACTORY_{n}") for n in ("APP", "TZ")])
			r.exclude("/.factory/")
			r.publish()
			(r.factory / "config.sh").unlink()  # publish writes the old file's addresses
			self.assertEqual("", r.ctx().cfg.get("FACTORY_APP"))

	def test_without_notes_of_its_own_a_run_reads_the_programs(self):
		with TempRepo() as r:
			(r.factory / "defaults" / "roles" / "qa.md").write_text("program\n", encoding="utf-8")
			r.publish()
			notes, _ = config.role_notes(context.read_settings(context.place(r.factory)), "qa")
			self.assertEqual([("program", "program\n")], [(n.source, n.text) for n in notes])


if __name__ == "__main__":
	unittest.main()
