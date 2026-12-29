"""post (what the navigator, architect and medic write to the tracker) over the GitHub fake: it files or comments
the record, and refuses one without its `Needs:` line, writing nothing (#47)."""
from __future__ import annotations

import contextlib
import io
import re
import unittest

from factory.cli import FACTORY_DIR
from factory.errors import Die, Usage
from factory.ports import dependencies_in
from fakegithub import Rig
from line import digest, needs, post

NEEDS = "Needs: find mistake classes that repeat in send-backs → by hand\n"

# Each station's record without the line: (station, the post arguments, with {file} for the record's path).
RECORDS = (
	("medic", ["7", "{file}"]),
	("architect", ["7", "{file}"]),
	("navigator", ["new", "{file}", "Show the queue", "builder:sonnet", "size:S"]),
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
		self.addCleanup(self.file.unlink, missing_ok=True)

	def post(self, *args: str) -> str:
		out = io.StringIO()
		with contextlib.redirect_stdout(out):
			self.assertEqual(0, post.run(self.rig.ctx, self.rig.tracker, self.rig.forge, [a.format(file=self.file) for a in args]))
		return out.getvalue()

	def write(self, text: str) -> None:
		self.file.write_text(text, encoding="utf-8", newline="\n")

	def test_new_files_the_record_as_an_issue_with_its_labels(self):
		self.write(f"Root cause: …\n\n{NEEDS}")
		self.assertEqual("ISSUE=8\n", self.post("new", "{file}", "Show the queue", "size:S"))
		issue = self.gh.items[8]
		self.assertEqual(("Show the queue", f"Root cause: …\n\n{NEEDS}".rstrip("\n"), "open"),
			(issue["title"], issue["body"], issue["state"]))
		self.assertEqual({"factory:idea", "size:S"}, self.gh.labels(8))

	def test_an_issue_written_from_the_template_is_filed(self):
		template = (FACTORY_DIR / "tests" / "shipped-issue-template.md").read_text(encoding="utf-8")
		self.assertEqual(needs.FORMAT, template.splitlines()[-1])
		self.assertEqual([], dependencies_in(template), "an unfilled Depends on line names no issue")
		filled = template.replace("#N", "#7").replace(needs.FORMAT, NEEDS.rstrip("\n"))
		self.write(filled)
		self.assertEqual("ISSUE=8\n", self.post("new", "{file}", "Show the queue", "size:S"))
		self.assertEqual(filled.rstrip("\n"), self.gh.items[8]["body"])
		self.assertEqual(["7"], dependencies_in(filled))

	def test_the_template_with_its_needs_line_untouched_is_refused(self):
		"""#278: the placeholder counted as a line that says what each need was done with."""
		self.write((FACTORY_DIR / "tests" / "shipped-issue-template.md").read_text(encoding="utf-8"))
		with self.assertRaises(Die):
			self.post("new", "{file}", "Show the queue", "size:S")
		self.assertEqual([7], list(self.gh.items))
		(line,) = re.findall(r"^Needs: .*$", (FACTORY_DIR / "roles" / "qa.md").read_text(encoding="utf-8"), re.M)
		with self.assertRaises(Die):
			needs.require(line, "QA's report template")
		needs.require(f"{needs.FORMAT}\n{NEEDS}", "a file that quotes the placeholder and has a line of its own")

	def test_any_other_stage_label_is_refused_and_nothing_is_filed(self):
		self.write(f"Root cause: …\n\n{NEEDS}")
		for name in ("design", "arch", "ready", "building", "review", "rework", "qa", "approved", "needs-human"):
			stage = f"factory:{name}"
			for label in (stage, stage.upper(), stage.title(), f" {stage}", f"{stage} "):
				with self.subTest(label=label):
					with self.assertRaises(Die) as e:
						self.post("new", "{file}", "Show the queue", "size:S", label, label)
					self.assertIn(f"files at factory:idea only, not {stage}: ", str(e.exception))
					self.assertIn("factory stage issue", str(e.exception))
					self.assertEqual([7], list(self.gh.items))

	def test_idea_and_report_labels_count_in_any_letter_case_or_spacing(self):
		self.write(f"Root cause: …\n\n{NEEDS}")
		for number, (label, filed) in enumerate(((" Factory:Idea", "factory:idea"), ("Factory:Compass ", "factory:compass")), start=8):
			with self.subTest(label=label):
				self.post("new", "{file}", "Show the queue", label, " Team:Core ")
				self.assertEqual({filed, "Team:Core"}, self.gh.labels(number))

	def test_labels_that_are_not_stages_file_as_before(self):
		self.write(f"Root cause: …\n\n{NEEDS}")
		self.post("new", "{file}", "Show the queue", "factory:idea", "from:improver", "needs:arch")
		self.assertEqual({"factory:idea", "from:improver", "needs:arch"}, self.gh.labels(8))

	def test_a_report_files_at_no_stage_so_the_digest_does_not_ask_to_approve_it(self):
		self.write(f"Report: …\n\n{NEEDS}")
		for number, (title, label) in enumerate((("🧭 Weekly compass 2026-12-21", "factory:compass"),
				("Polish", "factory:polish"), ("QA batch 2026-12-21", "factory:report"),
				("🔒 Weekly security 2026-12-21", "factory:report")), start=8):
			with self.subTest(label=label):
				self.post("new", "{file}", title, label)
				self.assertEqual({label}, self.gh.labels(number))
		self.assertNotIn("idea to approve", digest.build(self.rig.ctx, self.rig.tracker, self.rig.forge, "2026-12-20", "2026-12-21"))

	def test_a_report_with_another_stage_label_is_still_refused(self):
		self.write(f"Report: …\n\n{NEEDS}")
		with self.assertRaises(Die):
			self.post("new", "{file}", "Compass", "factory:compass", "factory:ready")
		self.assertEqual([7], list(self.gh.items))

	def test_an_item_gets_the_record_as_a_comment(self):
		self.write(f"## Approved architecture\n\nOne store per window.\n\n{NEEDS}")
		self.assertEqual("ISSUE=7\n", self.post("7", "{file}"))
		self.assertEqual([f"## Approved architecture\n\nOne store per window.\n\n{NEEDS}".rstrip("\n")], self.gh.comments(7))

	def test_each_stations_record_without_the_line_is_refused_and_nothing_is_written(self):
		for station, args in RECORDS:
			for text in ("Root cause: …\n", "Root cause: …\nNeeds: a retrospective\n"):
				with self.subTest(station=station, text=text):
					self.write(text)
					with self.assertRaises(Die) as e:
						self.post(*args)
					self.assertIn(f"{self.file} has no `Needs: <need> → <skill or \"by hand\">` line", str(e.exception))
					self.assertEqual([7], list(self.gh.items))
					self.assertEqual([], self.gh.comments(7))

	def test_a_missing_file_is_refused(self):
		with self.assertRaises(Die) as e:
			self.post("7", "{file}")
		self.assertIn(f"cannot read {self.file}", str(e.exception))
		self.assertEqual([], self.gh.comments(7))

	def test_usage(self):
		for args in ([], ["7"], ["new", "{file}"], ["new", "{file}", ""], ["7", "{file}", "extra"]):
			with self.subTest(args=args), self.assertRaises(Usage):
				self.post(*args)


if __name__ == "__main__":
	unittest.main()
