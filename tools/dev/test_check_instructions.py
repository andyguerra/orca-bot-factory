"""The check of the bots' instructions (check_instructions.py), on made-up texts and files. Run by verify.sh."""
import sys
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_instructions import problems  # noqa: E402

ROLE = "lines/dev/roles/qa.md"
FILES = {"lines/dev/roles/qa.md", "lines/dev/bin/run-app.sh", "tools/dev/verify.sh", "docs/agents/logs.md",
	"factory/bin/factory", "factory/roles/qa.md", "factory/bin/run-app.sh", "factory/config.sh"}


def found(text, once=(), exceptions=None, files=FILES):
	return problems({ROLE: text}, {"gate", "post"}.__contains__, files, set(once), exceptions or {})


class CheckInstructionsTest(unittest.TestCase):
	def test_an_unknown_command_is_named_with_its_file_and_line(self):
		for text in ("`factory nosuch <pr>`", "`<repo>/factory/bin/factory nosuch`", "`factory.cmd nosuch`", "`A=1 factory nosuch`",
			"`factory gate; factory nosuch`", "`(factory/bin/factory nosuch)`", "```\nfactory nosuch\n```"):
			with self.subTest(text):
				line = 3 if text.startswith("```") else 2
				self.assertEqual([f"{ROLE}:{line}: no command `factory nosuch`"], found("Run it:\n" + text))

	def test_a_known_command_a_placeholder_and_prose_pass(self):
		self.assertEqual([], found("the factory nosuch `factory gate` `factory <command>` `git clone the factory nosuch`"))

	def test_a_missing_file_is_named_with_its_file_and_line(self):
		for path in ("docs/agents/gone.md", "factory/roles/gone.md", "roles/gone.md", "docs/gone/", "factory/gone/<n>.md", "tools/dev/*.py"):
			with self.subTest(path):
				name = path.replace("<n>", "*")
				self.assertEqual([f"{ROLE}:2: no file `{name}`"], found(f"Read\n`{path}`."))

	def test_what_exists_passes_from_the_root_an_install_or_its_sources(self):
		self.assertEqual([], found("`docs/agents/logs.md:12` `docs/agents/` `docs/agents` `factory/config.sh` `roles/qa.md` `run-app.sh` `./tools/dev/verify.sh`"))

	def test_a_placeholder_or_glob_passes_while_something_fits(self):
		self.assertEqual([], found("`factory/roles/<station>.md` `factory/roles/*.md` `factory/bin/<this run's script>` `factory/bin/run-app.sh qa-$n`"))

	def test_a_renamed_file_fails_under_its_old_name_bare_or_with_its_folder(self):
		once = {"lines/dev/settings.sh", "old/tool.py"}
		self.assertEqual([f"{ROLE}:1: no file `settings.sh`", f"{ROLE}:1: no file `old/tool.py`"], found("`settings.sh` `old/tool.py`", once))

	def test_what_may_not_be_a_path_of_the_repo_passes(self):
		self.assertEqual([], found("`$STATE/docs/x.md` `~/docs/x.md` `<state>/docs/x.md` `https://a.b/docs/x.md` `C:/docs/x.md` `/docs/x.md` "
			"`origin/main` `nhip/error.log` `CLAUDE.md` `sys.stdout` docs/gone.md"))

	def test_a_code_span_over_two_lines_keeps_its_line_numbers(self):
		self.assertEqual([f"{ROLE}:3: no file `docs/gone.md`"], found("a\n`factory post 1\ndocs/gone.md` b"))

	def test_an_exception_excuses_its_path_and_what_is_under_its_folder(self):
		self.assertEqual([], found("`docs/product/GOALS.md` `docs/x.md`", exceptions={"docs/product/": "why", "docs/x.md": "why"}))

	def test_an_exception_no_text_needs_fails(self):
		for text in ("nothing", "`docs/agents/logs.md`"):
			with self.subTest(text):
				(line,) = found(text, exceptions={"docs/agents/logs.md": "why"})
				self.assertIn("exception `docs/agents/logs.md`", line)


if __name__ == "__main__":
	unittest.main()
