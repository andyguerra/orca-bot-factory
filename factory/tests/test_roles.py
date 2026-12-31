"""Each station's role file names what its steps need inside those steps, not in a separate list a run reads and skips;
the stations that `open-pr`, `verdict` and `post` hold to a `Needs:` line are told its exact format; a run sees it, because
`factory start` prints it (#26, #47)."""
from __future__ import annotations

import re
import unittest

from factory.cli import FACTORY_DIR
from factorytest import TempRepo
from line import needs, open_pr

STATIONS = ("builder-opus", "builder-sonnet", "reviewer", "qa", "shipper", "medic", "improver", "security", "architect", "navigator")
# open-pr for the builders, verdict for review and QA, post for the rest
HELD_TO_THE_LINE = ("builder-opus", "builder-sonnet", "reviewer", "qa", "improver", "medic", "architect", "navigator")


def role(station: str) -> str:
	return (FACTORY_DIR / "defaults" / "roles" / f"{station}.md").read_text(encoding="utf-8")


class RoleNeedsTest(unittest.TestCase):
	def test_no_role_file_keeps_its_needs_in_a_separate_section(self):
		for station in STATIONS:
			with self.subTest(station):
				self.assertIsNone(re.search(r"^#+ .*\bneed", role(station), re.M | re.I))

	def test_the_stations_held_to_the_line_are_told_its_format(self):
		for station in HELD_TO_THE_LINE:
			with self.subTest(station):
				self.assertIn(needs.FORMAT, role(station))

	def test_the_builders_are_told_the_format_of_the_checked_line(self):
		for station in ("builder-opus", "builder-sonnet"):
			with self.subTest(station):
				self.assertIn(open_pr.CHECKED_FORMAT, role(station))
		self.assertIn(open_pr.CHECKED_FORMAT, (FACTORY_DIR / "PLAYBOOK.md").read_text(encoding="utf-8"))

	def test_start_for_the_build_station_prints_the_builders_needs_in_their_steps(self):
		with TempRepo() as r:
			for code in ("bin", "py", "spec", "tests"):  # keep the engine's code out of the commit, as test_workspace does
				r.exclude(f"/factory/{code}/")
			r.publish()
			done = r.run_factory("start", "builder-opus", cwd=r.tmp)
			self.assertEqual(0, done.returncode, done.stderr.decode("utf-8", "replace"))
			printed = done.stdout.decode("utf-8").split("===== factory/defaults/roles/builder-opus.md (the program's notes)\n", 1)[1].split("\n===== ", 1)[0]
			(gate,) = [line for line in printed.splitlines() if line.startswith("- Gate:")]
			self.assertIn("Before it: a slop and style cleanup of your own diff", gate)
			self.assertIn(needs.FORMAT, printed)


if __name__ == "__main__":
	unittest.main()
