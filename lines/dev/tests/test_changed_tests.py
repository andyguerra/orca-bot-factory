"""changed-tests (the old tests a pull request changed, for the Reviewer), over a real checkout with an origin."""
from __future__ import annotations

import contextlib
import io
import unittest

from factory.errors import Die, Usage
from line import changed_tests
from linerig import BuilderRig

RIG: BuilderRig
OLD = "".join(f"line {i}\n" for i in range(10))


def old(path: str) -> str:
	"""The file's text on main: its own, so git pairs a renamed file with its own old one."""
	return OLD.replace("line", path)


def setUpModule():
	global RIG
	RIG = BuilderRig()
	for path in ("tests/test_a.py", "tests/test_b.py", "test_x.py", "src/app.py", "src/CartTests.cs"):
		RIG.write(path, old(path))
	RIG.write("tests/data.bin", b"\0old")
	RIG.git("add", "-A")
	RIG.git("commit", "-q", "-m", "old tests")
	RIG.git("push", "-q", "origin", "main")


def tearDownModule():
	RIG.close()


def listed(sha: str) -> list[str]:
	out = io.StringIO()
	with contextlib.redirect_stdout(out):
		rc = changed_tests.run(RIG.ctx, [sha])
	assert rc == 0, rc
	return out.getvalue().splitlines()


class ChangedTestsTest(unittest.TestCase):
	def setUp(self):
		RIG.fresh_branch("work")

	def move(self, path: str, to: str) -> str:
		(RIG.root / to).parent.mkdir(parents=True, exist_ok=True)
		RIG.git("mv", path, to)
		RIG.git("commit", "-q", "-m", "move")
		return RIG.git("rev-parse", "HEAD").strip()

	def assert_nothing(self, sha: str):
		lines = listed(sha)
		self.assertEqual(1, len(lines), lines)
		self.assertTrue(lines[0].startswith("no old test file "), lines)

	def test_a_changed_line_is_listed_and_new_cases_are_not(self):
		RIG.commit("tests/test_a.py", old("tests/test_a.py").replace("py 3\n", "py three\n"))
		sha = RIG.commit("tests/test_b.py", old("tests/test_b.py") + OLD)
		self.assertEqual(["tests/test_a.py: 1 changed or removed"], listed(sha))

	def test_a_test_outside_a_tests_folder_is_known_by_its_name(self):
		self.assertEqual(["src/CartTests.cs: 2 changed or removed"],
			listed(RIG.commit("src/CartTests.cs", "".join(old("src/CartTests.cs").splitlines(True)[2:]))))

	def test_new_tests_and_other_files_are_not_listed(self):
		RIG.commit("tests/test_new.py", "new\n")
		self.assert_nothing(RIG.commit("src/app.py", "rewritten\n"))

	def test_a_deleted_test_is_listed_with_its_lines(self):
		RIG.git("rm", "-q", "tests/test_a.py")
		self.assertEqual(["tests/test_a.py: deleted, 10 changed or removed"], listed(RIG.commit()))

	def test_a_test_renamed_to_no_test_is_listed(self):
		self.assertEqual(["test_x.py: renamed to x.py, no longer a test, 0 changed or removed"], listed(self.move("test_x.py", "x.py")))

	def test_a_test_renamed_inside_its_tests_folder_so_no_runner_finds_it_is_listed(self):
		self.assertEqual(["tests/test_a.py: renamed to tests/a.py, no longer a test, 0 changed or removed"],
			listed(self.move("tests/test_a.py", "tests/a.py")))

	def test_a_test_moved_to_another_test_folder_unchanged_is_not_listed(self):
		self.assert_nothing(self.move("tests/test_a.py", "sub/tests/test_a.py"))

	def test_a_test_moved_and_changed_is_listed_with_its_new_place(self):
		self.move("tests/test_a.py", "sub/tests/test_a.py")
		sha = RIG.commit("sub/tests/test_a.py", old("tests/test_a.py").replace("py 3\n", "py three\n"))
		self.assertEqual(["tests/test_a.py: renamed to sub/tests/test_a.py, 1 changed or removed"], listed(sha))

	def test_a_changed_binary_test_file_is_listed(self):
		self.assertEqual(["tests/data.bin: binary, lines not counted"], listed(RIG.commit("tests/data.bin", b"\0new")))

	def test_a_binary_test_file_that_only_moved_or_changed_mode_is_not_listed(self):
		self.assert_nothing(self.move("tests/data.bin", "sub/tests/data.bin"))
		RIG.git("update-index", "--chmod=+x", "sub/tests/data.bin")
		RIG.git("commit", "-q", "-m", "mode")
		self.assert_nothing(RIG.git("rev-parse", "HEAD").strip())

	def test_what_others_changed_on_main_is_not_listed(self):
		sha = RIG.commit("src/app.py", "mine\n")
		RIG.git("checkout", "-q", "main")
		try:
			RIG.commit("tests/test_b.py", "theirs\n")
			RIG.git("push", "-q", "origin", "main")
			self.assert_nothing(sha)
		finally:
			RIG.git("reset", "-q", "--hard", "HEAD~1")
			RIG.git("push", "-q", "-f", "origin", "main")


class CannotCompareTest(unittest.TestCase):
	def refused(self, sha: str) -> str:
		out = io.StringIO()
		with contextlib.redirect_stdout(out), self.assertRaises(Die) as e:
			changed_tests.run(RIG.ctx, [sha])
		self.assertEqual("", out.getvalue())
		return str(e.exception)

	def test_an_unknown_commit(self):
		self.assertIn("cannot compare", self.refused("0" * 40))

	def test_no_common_history(self):
		tree = RIG.git("rev-parse", "main^{tree}").strip()
		self.assertIn("cannot compare", self.refused(RIG.git("commit-tree", tree, "-m", "unrelated").strip()))

	def test_a_commit_main_already_has(self):
		"""The Reviewer's own checkout is at main: its HEAD given by mistake must not read as a pull request that left the tests alone."""
		self.assertIn("already on origin/main", self.refused(RIG.git("rev-parse", "main").strip()))

	def test_a_wrong_call(self):
		with self.assertRaises(Usage):
			changed_tests.run(RIG.ctx, [])


if __name__ == "__main__":
	unittest.main()
