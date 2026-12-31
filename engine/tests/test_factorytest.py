"""The test rig itself: a temp repo starts from the line's shipped settings (#9), leaves out the owner's project.env
(#146) and catches a launcher started without its code (#60)."""
from __future__ import annotations

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import factorytest
from factory import host
from factory.cli import FACTORY_DIR


class OwnerEditsTest(unittest.TestCase):
	def test_a_temp_repo_ignores_the_owners_config_and_station_table(self):
		with tempfile.TemporaryDirectory() as d:
			installed = Path(d) / "factory"
			shutil.copytree(FACTORY_DIR, installed, ignore=shutil.ignore_patterns("__pycache__"))
			with open(installed / "config.sh", "a", encoding="utf-8", newline="\n") as f:
				f.write('FACTORY_BASE="owner-branch"\n')
			(installed / "stations.tsv").write_text("# the owner kept no stations\n", encoding="utf-8")
			with mock.patch.object(factorytest, "FACTORY_DIR", installed), factorytest.TempRepo() as repo:
				base = repo.ctx().cfg.get("FACTORY_BASE")
				table = (repo.factory / "stations.tsv").read_text(encoding="utf-8")
		self.assertEqual("main", base)
		self.assertIn("build-opus\t", table)

	def test_a_temp_repo_ignores_the_owners_board_and_digest_issue(self):
		with tempfile.TemporaryDirectory() as d:
			installed = Path(d) / "factory"
			shutil.copytree(FACTORY_DIR, installed, ignore=shutil.ignore_patterns("__pycache__"))
			(installed / "project.env").write_text("FACTORY_PROJECT_ID=owner-board\nFACTORY_DIGEST_ISSUE=987654\n", encoding="utf-8")
			with mock.patch.object(factorytest, "FACTORY_DIR", installed), factorytest.TempRepo() as repo:
				cfg = repo.ctx().cfg
		self.assertNotEqual("owner-board", cfg.get("FACTORY_PROJECT_ID"))
		self.assertNotEqual("987654", cfg.get("FACTORY_DIGEST_ISSUE"))


class LauncherWithoutCodeTest(unittest.TestCase):
	def launch(self, repo: factorytest.TempRepo) -> int:
		launcher = repo.factory / "bin" / ("factory.cmd" if host.WINDOWS else "factory")
		return subprocess.run([str(launcher), "no-such-command"], env=repo.fake_orca_env(), capture_output=True).returncode

	def test_a_launcher_started_without_install_code_fails_the_test(self):
		repo = factorytest.TempRepo()
		self.assertNotEqual(0, self.launch(repo))  # all a test that expects a failure would see
		with self.assertRaisesRegex(AssertionError, "install_code"):
			repo.close()
		self.assertFalse(repo.tmp.exists())

	def test_a_launcher_with_its_code_closes_quietly(self):
		repo = factorytest.TempRepo()
		repo.install_code()
		self.assertNotEqual(0, self.launch(repo))
		repo.close()
