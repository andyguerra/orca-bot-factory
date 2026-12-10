"""Dependencies between issues: the "Depends on" line of an item's body (ports.dependencies_in) and the tracker's
open_dependencies over the GitHub fake. Ported from the old deps-test.sh."""
from __future__ import annotations

import unittest

from factory.ports import Unverified, dependencies_in
from fakegithub import Rig


class DependenciesInTest(unittest.TestCase):
	def test_ids_come_once_each_in_the_order_written(self):
		self.assertEqual(["10", "2"], dependencies_in("Depends on: #10, #2, #10"))

	def test_a_key_of_another_tracker_is_read_too(self):
		self.assertEqual(["ABC-7", "7"], dependencies_in("Depends on: ABC-7, #7"))

	def test_only_the_depends_on_lines_count(self):
		self.assertEqual(["3"], dependencies_in("See #11 and ABC-1\nDepends on: #3\nNot for #12 either"))

	def test_both_spellings_in_any_case(self):
		for line in ("depends on #4", "DEPENDS ON #4", "Phụ thuộc: #4", "PHỤ THUỘC #4"):
			self.assertEqual(["4"], dependencies_in(line), line)

	def test_the_item_itself_is_dropped(self):
		self.assertEqual(["10"], dependencies_in("Phụ thuộc: #6, #10", "6"))


class OpenDependenciesTest(unittest.TestCase):
	"""Issues: 1 no dependency; 2 depends on closed #10; 3 on #10 and #11 (11 is open); 4 has the upper-case legacy line;
	5 mentions #11 on another line; 6 depends on itself and #10; 7 cannot be read; 8 depends on #10 and #12 (12 cannot be read);
	9 depends on #13, a merged pull request."""

	BODIES = {1: "Nothing here", 2: "x\n**Depends on: #10 (merge first).**\n", 3: "**Depends on: #10, #11 (merge first).**\n",
		4: "PHỤ THUỘC #11\n", 5: "See #11 for more\n", 6: "Phụ thuộc: #6, #10\n", 7: "Depends on: #10\n",
		8: "Depends on: #10, #12\n", 9: "Depends on: #13\n"}

	@classmethod
	def setUpClass(cls):
		cls.rig = Rig()

	@classmethod
	def tearDownClass(cls):
		cls.rig.close()

	def setUp(self):
		self.rig.reset()
		gh = self.gh = self.rig.gh
		for n, body in self.BODIES.items():
			gh.add_issue(number=n, body=body)
		gh.add_issue(number=10, state="closed")
		gh.add_issue(number=11)
		gh.add_issue(number=12)
		gh.add_pr(number=13, state="closed", merged_at="2026-01-01T00:00:00Z")

	def waits(self, n: int) -> list[str]:
		return self.rig.tracker.open_dependencies(str(n))

	def test_K4_no_dependency_line(self):
		"""K4 no dependency line"""
		self.assertEqual([], self.waits(1))

	def test_K1_dependency_closed(self):
		"""K1 dependency closed"""
		self.assertEqual([], self.waits(2))

	def test_K2_one_dependency_still_open(self):
		"""K2 one dependency still open"""
		self.assertEqual(["11"], self.waits(3))

	def test_upper_case(self):
		"""upper case"""
		self.assertEqual(["11"], self.waits(4))

	def test_N_on_another_line_is_ignored(self):
		"""#N on another line is ignored"""
		self.assertEqual([], self.waits(5))

	def test_self_reference_does_not_count(self):
		"""self-reference does not count"""
		self.assertEqual([], self.waits(6))

	def test_body_unreadable_is_an_error(self):
		"""body unreadable → error"""
		self.gh.fail("GET", "issues/7", 503)
		with self.assertRaises(Unverified) as e:
			self.waits(7)
		self.assertIn("could not read #7 to check dependencies", str(e.exception))

	def test_state_unreadable_is_an_error(self):
		"""state unreadable → error"""
		self.gh.fail("GET", "issues/12", 503)
		with self.assertRaises(Unverified) as e:
			self.waits(8)
		self.assertIn("could not read the state of #12 (dependency of #8)", str(e.exception))

	def test_a_dependency_that_does_not_exist_is_unverified_not_closed(self):
		self.gh.add_issue(number=20, body="Depends on: #99")
		with self.assertRaises(Unverified):
			self.waits(20)

	def test_merged_PR_counts_as_done(self):
		"""merged PR counts as done"""
		self.assertEqual([], self.waits(9))

	def test_a_key_of_another_tracker_is_not_an_issue_here(self):
		self.gh.add_issue(number=21, body="Depends on: ABC-7, #11")
		self.assertEqual(["11"], self.waits(21))

	def test_the_lanes_ready_list(self):
		"""ready issues: the lane's ready issues, lowest first, only the owner's"""
		gh = self.gh
		for n, who in ((40, "acme"), (30, "acme"), (35, "stranger"), (31, "acme")):
			gh.add_issue(number=n, labels=["factory:ready", "builder:sonnet"], author=who)
		gh.add_issue(number=36, labels=["factory:ready", "builder:opus"])
		self.assertEqual(["30", "31", "40"], [i.id for i in self.rig.tracker.query("ready", ["builder:sonnet"])])


if __name__ == "__main__":
	unittest.main()
