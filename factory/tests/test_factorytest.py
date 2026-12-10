"""The test rig starts from the line's shipped settings, so an owner's edits to config.sh or stations.tsv never fail a test (#9)."""
from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import factorytest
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
