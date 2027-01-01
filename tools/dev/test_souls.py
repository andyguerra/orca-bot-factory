"""The nine souls share one "How I run in Orca" section, byte for byte, and no soul names a script this repo lacks (#165).
Run by verify.sh from the source tree: a fresh install has no bots/."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SECTION = re.compile(r"^## How I run in Orca\r?\n.*?(?=^## )", re.M | re.S)
SCRIPT = re.compile(r"factory/bin/([\w.-]*\w)|([\w-]+\.sh)\b")


def souls() -> dict[str, str]:
	"""bot folder -> its soul, line endings as they are on disk."""
	return {p.parent.name: p.read_bytes().decode("utf-8") for p in sorted((ROOT / "bots").glob("*/SOUL.md"))}


class SoulsTest(unittest.TestCase):
	def test_the_shared_section_is_identical_in_the_nine_souls(self):
		found = {bot: SECTION.findall(text) for bot, text in souls().items()}
		self.assertEqual(9, len(found), sorted(found))
		for bot, sections in found.items():
			with self.subTest(bot):
				self.assertEqual(1, len(sections), "one 'How I run in Orca' section")
				self.assertEqual(found["dinesh"], sections, "the section differs from bots/dinesh/SOUL.md")

	def test_no_soul_names_a_script_this_repo_lacks(self):
		have = {p.name for d in [ROOT / "engine/bin", *ROOT.glob("lines/*"), *ROOT.glob("lines/*/bin")] for p in d.iterdir()}
		for bot, text in souls().items():
			with self.subTest(bot):
				self.assertEqual(set(), {a or b for a, b in SCRIPT.findall(text)} - have)


if __name__ == "__main__":
	unittest.main()
