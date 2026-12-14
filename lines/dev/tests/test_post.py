"""post (what the improver, medic, architect and navigator write to the tracker) over the GitHub fake: it files or comments
the record, and refuses one without its `Needs:` line, writing nothing (#47)."""
from __future__ import annotations

import contextlib
import io
import unittest

from factory.errors import Die, Usage
from fakegithub import Rig
from line import post

NEEDS = "Needs: find mistake classes that repeat in send-backs → by hand\n"

# Each station's record without the line: (station, the post arguments, with {file} for the record's path).
RECORDS = (
	("improver", ["new", "{file}", "Builders skip the self-review", "factory:idea", "from:improver"]),
	("medic", ["new", "{file}", "Release fails on a locked file", "factory:idea"]),
	("architect", ["7", "{file}"]),
	("navigator", ["new", "{file}", "Show the queue", "factory:ready", "builder:sonnet", "size:S"]),
)


class PostTest(unittest.TestCase):
	@classmethod
	def setUpClass(cls):
		cls.rig = Rig()

	@classmethod
	def tearDownClass(cls):
		cls.rig.close()

	def setUp(self):
		self.rig.reset()
		self.gh = self.rig.gh
		self.gh.add_issue(number=7, title="Split the store", labels=["factory:arch"])
		self.file = self.rig.ctx.state_dir / "record.md"

	def post(self, *args: str) -> str:
		out = io.StringIO()
		with contextlib.redirect_stdout(out):
			self.assertEqual(0, post.run(self.rig.ctx, self.rig.tracker, self.rig.forge, [a.format(file=self.file) for a in args]))
		return out.getvalue()

	def write(self, text: str) -> None:
		self.file.write_text(text, encoding="utf-8", newline="\n")

	def test_new_files_the_record_as_an_issue_with_its_labels(self):
		self.write(f"Root cause: …\n\n{NEEDS}")
		self.assertEqual("ISSUE=8\n", self.post("new", "{file}", "Builders skip the self-review", "factory:idea", "from:improver"))
		issue = self.gh.items[8]
		self.assertEqual(("Builders skip the self-review", f"Root cause: …\n\n{NEEDS}".rstrip("\n"), "open"),
			(issue["title"], issue["body"], issue["state"]))
		self.assertEqual({"factory:idea", "from:improver"}, self.gh.labels(8))

	def test_an_item_gets_the_record_as_a_comment(self):
		self.write(f"## Approved architecture\n\nOne store per window.\n\n{NEEDS}")
		self.assertEqual("ISSUE=7\n", self.post("7", "{file}"))
		self.assertEqual([f"## Approved architecture\n\nOne store per window.\n\n{NEEDS}".rstrip("\n")], self.gh.comments(7))

	def test_each_stations_record_without_the_line_is_refused_and_nothing_is_written(self):
		for station, args in RECORDS:
			for text in ("Root cause: …\n", "Root cause: …\nNeeds: a retrospective\n"):
				with self.subTest(station=station, text=text):
					self.rig.reset()
					self.gh = self.rig.gh
					self.gh.add_issue(number=7, title="Split the store", labels=["factory:arch"])
					self.write(text)
					with self.assertRaises(Die) as e:
						self.post(*args)
					self.assertIn(f"{self.file} has no `Needs: <need> → <skill or \"by hand\">` line", str(e.exception))
					self.assertEqual([7], list(self.gh.items))
					self.assertEqual([], self.gh.comments(7))

	def test_a_missing_file_is_refused(self):
		self.file.unlink(missing_ok=True)
		with self.assertRaises(Die) as e:
			self.post("7", "{file}")
		self.assertIn(f"cannot read {self.file}", str(e.exception))
		self.assertEqual([], self.gh.comments(7))

	def test_usage(self):
		for args in ([], ["7"], ["new", "{file}"], ["new", "{file}", ""], ["7", "{file}", "extra"], ["new", "{file}"]):
			with self.subTest(args=args), self.assertRaises(Usage):
				self.post(*args)


if __name__ == "__main__":
	unittest.main()
