"""Each station's role file says what its steps need in plain words, and a run sees it: `factory start` prints it (#26)."""
from __future__ import annotations

import unittest

from factory.cli import FACTORY_DIR
from factorytest import TempRepo

NEEDS = "\n## What the steps need\n\n- "
STATIONS = ("builder-opus", "builder-sonnet", "reviewer", "qa", "shipper", "medic", "improver", "security")


class RoleNeedsTest(unittest.TestCase):
	def test_every_station_role_file_lists_what_its_steps_need(self):
		for station in STATIONS:
			with self.subTest(station):
				self.assertIn(NEEDS, (FACTORY_DIR / "roles" / f"{station}.md").read_text(encoding="utf-8"))

	def test_start_for_the_build_station_prints_the_builders_needs(self):
		with TempRepo() as r:
			for code in ("bin", "py", "spec", "tests"):  # keep the engine's code out of the commit, as test_workspace does
				r.exclude(f"/factory/{code}/")
			r.publish()
			done = r.run_factory("start", "builder-opus", cwd=r.tmp)
			self.assertEqual(0, done.returncode, done.stderr.decode("utf-8", "replace"))
			role = done.stdout.decode("utf-8").split("===== factory/roles/builder-opus.md\n", 1)[1].split("\n===== ", 1)[0]
			self.assertIn(NEEDS, role)
			self.assertIn("a failing test first", role)


if __name__ == "__main__":
	unittest.main()
