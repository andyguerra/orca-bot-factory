"""The files a bot reads at the start of a run carry no placeholder or another project's leftovers, and no PLAYBOOK heading
restates `stations.tsv` (#54). The setup steps install this factory, not the one it was forked from (#261)."""
from __future__ import annotations

import json
import os
import re
import unittest
from pathlib import Path

from factory.cli import FACTORY_DIR

LEFTOVERS = ("acme/app", "Puff", "Godot", "TOBI_")
FILLED_IN_BY_INSTALL = "FACTORY_REPO="
THIS_FACTORY = "andyguerra/orca-bot-factory"
BOT_METRICS = "ngoclinh93qt/orca-bot-metrics"
SETUP_DOCS = ("README.md", "docs/INSTALL.md", "skill/orca-bot-factory/SKILL.md")
SOURCE = os.environ.get("FACTORY_SOURCE")  # set by test.sh: an installed factory/ has no setup docs


def agent_files():
	return [FACTORY_DIR / "PLAYBOOK.md", FACTORY_DIR / "tests" / "shipped-config.sh", *sorted(FACTORY_DIR.glob("RUN*.md")), *sorted((FACTORY_DIR / "roles").glob("*.md"))]


class AgentFilesTest(unittest.TestCase):
	def test_no_placeholder_or_leftover_from_another_project(self):
		for path in agent_files():
			text = "\n".join(l for l in path.read_text(encoding="utf-8").splitlines() if not l.startswith(FILLED_IN_BY_INSTALL))
			for word in LEFTOVERS:
				with self.subTest(file=path.name, word=word):
					self.assertNotIn(word, text)

	def test_playbook_headings_do_not_restate_the_models_or_the_schedule(self):
		for line in (FACTORY_DIR / "PLAYBOOK.md").read_text(encoding="utf-8").splitlines():
			if line.startswith("#"):
				with self.subTest(line):
					self.assertIsNone(re.search(r"→|\bat :|\d{1,2}:\d{2}", line))


@unittest.skipUnless(SOURCE, "the setup docs are only in the factory's source; test.sh sets FACTORY_SOURCE")
class SetupDocsTest(unittest.TestCase):
	def test_setup_steps_install_this_factory(self):
		for doc in SETUP_DOCS:
			text = (Path(SOURCE) / doc).read_text(encoding="utf-8")
			repos = [re.sub(r"^https://github\.com/|\.git$", "", r) for r in re.findall(r"(?:git clone|orca plugin install|^Source:)\s+([^\s`]+)", text, re.M)]
			with self.subTest(doc):
				self.assertIn(THIS_FACTORY, repos)
				self.assertEqual([], [r for r in repos if r not in (THIS_FACTORY, BOT_METRICS)])

	def test_plugin_manifest_names_this_repository(self):
		manifest = json.loads((Path(SOURCE) / "orca-plugin.json").read_text(encoding="utf-8"))
		self.assertEqual(f"https://github.com/{THIS_FACTORY}", manifest["repository"])


if __name__ == "__main__":
	unittest.main()
