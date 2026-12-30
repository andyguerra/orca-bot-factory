"""release-folder: leftovers that are hard to remove. The other cases run through release.sh, in release-test.sh."""
from __future__ import annotations

import unittest
from unittest import mock

from factory import host
from factory.errors import Die
from line import release_folder
from linerig import BuilderRig


class LeftoverTest(unittest.TestCase):
	def setUp(self):
		self.rig = BuilderRig(verify="true")
		self.addCleanup(self.rig.close)
		self.commit = self.rig.git("rev-parse", "main").strip()

	def add(self):
		return release_folder.add(self.rig.ctx, self.commit)

	def test_a_leftover_something_holds_stops_the_release_and_the_next_run_removes_it(self):
		folder = self.add()
		(folder / "held").write_text("x")
		remove_tree = host.remove_tree

		def held(path):
			if path.name == "held":
				raise PermissionError(f"in use: {path}")
			remove_tree(path)
		with mock.patch.object(host, "remove_tree", held), self.assertRaisesRegex(Die, "could not remove .*in use"):
			self.add()
		self.assertTrue((folder / "held").exists())
		self.assertEqual(folder, self.add())
		self.assertFalse((folder / "held").exists())

	def test_a_leftover_with_paths_over_260_characters_is_removed(self):
		folder = self.add()
		(release_folder._any_length(folder) / "node_modules" / ("a" * 120) / ("b" * 120)).mkdir(parents=True)
		self.add()
		self.assertFalse((folder / "node_modules").exists())

	def test_an_emptied_leftover_that_git_still_lists_does_not_stop_the_release(self):
		folder = self.add()
		for entry in folder.iterdir():
			host.remove_tree(entry)
		self.assertEqual(folder, self.add())


if __name__ == "__main__":
	unittest.main()
