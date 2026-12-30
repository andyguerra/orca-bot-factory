"""release-folder: a leftover that a process still holds. The other cases run through release.sh, in release-test.sh."""
from __future__ import annotations

import unittest
from unittest import mock

from factory import host
from factory.errors import Die
from line import release_folder
from linerig import BuilderRig


class HeldLeftoverTest(unittest.TestCase):
	def test_a_leftover_something_holds_stops_the_release_and_the_next_run_removes_it(self):
		rig = BuilderRig(verify="true")
		self.addCleanup(rig.close)
		commit = rig.git("rev-parse", "main").strip()
		folder = release_folder.add(rig.ctx, commit)
		(folder / "held").write_text("x")
		remove_tree = host.remove_tree

		def held(path):
			if path == folder / "held":
				raise PermissionError(f"in use: {path}")
			remove_tree(path)
		with mock.patch.object(host, "remove_tree", held), self.assertRaisesRegex(Die, "could not remove .*in use"):
			release_folder.add(rig.ctx, commit)
		self.assertTrue((folder / "held").exists())
		self.assertEqual(folder, release_folder.add(rig.ctx, commit))
		self.assertFalse((folder / "held").exists())


if __name__ == "__main__":
	unittest.main()
