"""The files a bot reads at the start of a run carry no placeholder or another project's leftovers, and no PLAYBOOK heading
restates `stations.tsv` (#54)."""
from __future__ import annotations

import re
import unittest

from factory.cli import FACTORY_DIR

LEFTOVERS = ("acme/app", "Puff", "Godot", "TOBI_")


def agent_files():
	return [FACTORY_DIR / "PLAYBOOK.md", FACTORY_DIR / "tests" / "shipped-config.sh", *sorted(FACTORY_DIR.glob("RUN*.md")), *sorted((FACTORY_DIR / "roles").glob("*.md"))]


class AgentFilesTest(unittest.TestCase):
	def test_no_placeholder_or_leftover_from_another_project(self):
		for path in agent_files():
			# the shipped config.sh keeps the FACTORY_REPO placeholder that install.sh fills in
			text = "\n".join(l for l in path.read_text(encoding="utf-8").splitlines() if not l.startswith("FACTORY_REPO="))
			for word in LEFTOVERS:
				with self.subTest(file=path.name, word=word):
					self.assertNotIn(word, text)

	def test_playbook_headings_do_not_restate_the_models_or_the_schedule(self):
		for line in (FACTORY_DIR / "PLAYBOOK.md").read_text(encoding="utf-8").splitlines():
			if line.startswith("#"):
				with self.subTest(line):
					self.assertIsNone(re.search(r"→|\bat :|\d{1,2}:\d{2}", line))


if __name__ == "__main__":
	unittest.main()
