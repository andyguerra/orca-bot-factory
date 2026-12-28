"""The design checks (design_checks.py) and the command that installs their Ruff (setup_ruff.py), over throwaway repos.
Needs the pinned Ruff, as verify.sh itself does. Run by verify.sh."""
import contextlib
import hashlib
import io
import subprocess
import sys
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import design_checks
import setup_ruff

ROOT = Path(__file__).resolve().parents[2]
RUFF = setup_ruff.path(ROOT)
SETTINGS = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
MODULE = "engine/py/factory/a.py"


def function(name: str, complexity: int, comment: str = "") -> str:
	return f"def {name}(x):{comment}\n" + "\tif x:\n\t\tpass\n" * (complexity - 1)


def excepted(name: str) -> str:
	return function(name, 16, "  # noqa: C901 a reason")


class Repo(unittest.TestCase):
	def setUp(self):
		tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
		self.addCleanup(tmp.cleanup)
		self.tmp = Path(tmp.name).resolve()
		self.repo = self.tmp / "repo"
		self.write("lines/dev/py/line/b.py", "")
		self.git("init", "-q", "-b", "main")

	def git(self, *args: str) -> None:
		subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "-C", str(self.repo), *args], check=True, capture_output=True)

	def write(self, name: str, text: str) -> None:
		p = self.repo / name
		p.parent.mkdir(parents=True, exist_ok=True)
		p.write_text(text, encoding="utf-8")

	def on_main(self, code: str, settings: str | None = SETTINGS) -> None:
		self.write(MODULE, code)
		if settings is not None:
			self.write("pyproject.toml", settings)
		self.git("add", "-A")
		self.git("commit", "-qm", "main")
		self.git("switch", "-qc", "branch")

	def check(self, base: str = "main") -> tuple[int, str]:
		out = io.StringIO()
		with contextlib.redirect_stdout(out):
			rc = design_checks.check(self.repo, base, RUFF)
		return rc, out.getvalue()

	def assertFails(self, *words: str, base: str = "main") -> None:
		rc, out = self.check(base)
		self.assertEqual(1, rc, out)
		for w in words:
			self.assertIn(w, out)

	def assertPasses(self) -> None:
		rc, out = self.check()
		self.assertEqual(0, rc, out)


class Complexity(Repo):
	def test_15_passes_and_16_fails_with_the_name_the_number_and_the_limit(self):
		self.on_main("")
		self.write(MODULE, function("fits", 15))
		self.assertPasses()
		self.write(MODULE, function("too_much", 16))
		self.assertFails("a.py:1", "too_much", "16 > 15")

	def test_a_line_s_code_is_checked_too(self):
		self.on_main("")
		self.write("lines/dev/py/line/b.py", function("too_much", 16))
		self.assertFails("b.py:1")

	def test_an_exception_no_longer_needed_fails(self):
		self.on_main(excepted("f"))
		self.write(MODULE, function("f", 15, "  # noqa: C901 a reason"))
		self.assertFails("RUF100")


class HiddenFailures(Repo):
	def test_an_error_swallowed_in_silence_fails_with_its_line_and_rule(self):
		self.on_main("")
		self.write(MODULE, "try:\n\tprint()\nexcept Exception:\n\tpass\n")
		self.assertFails("a.py:3", "S110")


class ExceptionsOnlyShrink(Repo):
	def test_one_more_than_main_fails_whatever_its_form(self):
		self.on_main(excepted("old"))
		self.assertPasses()
		more = {
			"with a reason": excepted("new"),
			"every rule": function("new", 16, "  # noqa"),
			"a range": "# ruff: disable[C901]\n" + function("new", 16) + "# ruff: enable[C901]\n",
		}
		for form, code in more.items():
			with self.subTest(form):
				self.write(MODULE, excepted("old") + code)
				self.assertFails("C901", "2 exceptions", "main has 1")

	def test_a_whole_file_exception_counts_every_function_it_covers(self):
		self.on_main(excepted("old"))
		self.write(MODULE, "# ruff: noqa: C901\n" + function("old", 16) + function("new", 16))
		self.assertFails("2 exceptions")

	def test_an_exception_in_the_settings_counts(self):
		self.on_main("")
		self.write(MODULE, function("new", 16))
		self.write("pyproject.toml", SETTINGS + '\n[tool.ruff.lint.per-file-ignores]\n"a.py" = ["C901"]\n')
		self.assertFails("1 exception,", "main has 0")

	def test_every_other_setting_that_excepts_a_file_fails(self):
		self.on_main("")
		self.write(MODULE, function("new", 16))
		self.write("other.toml", 'extend-exclude = ["a.py"]\n')
		for form, settings in {
			"extend-per-file-ignores": SETTINGS + '\n[tool.ruff.lint.extend-per-file-ignores]\n"a.py" = ["C901"]\n',
			"extend-exclude": SETTINGS + '\n[tool.ruff]\nextend-exclude = ["a.py"]\n',
			"extend-exclude in the file it extends": SETTINGS + '\n[tool.ruff]\nextend = "other.toml"\n',
			"exclude": SETTINGS + '\n[tool.ruff]\nexclude = ["a.py"]\n',
			"include": SETTINGS + '\n[tool.ruff]\ninclude = ["**/b.py"]\n',
			"lint.exclude": SETTINGS.replace("[tool.ruff.lint]\n", '[tool.ruff.lint]\nexclude = ["a.py"]\n'),
		}.items():
			with self.subTest(form):
				self.write("pyproject.toml", settings)
				self.assertFails()

	def test_a_file_git_ignores_counts(self):
		self.on_main("")
		self.write(MODULE, function("new", 16))
		self.write(".gitignore", "a.py\n")
		self.assertFails("1 exception,", "main has 0")

	def test_an_exception_may_move_to_another_function(self):
		self.on_main(excepted("old"))
		self.write(MODULE, excepted("new"))
		self.assertPasses()

	def test_main_s_exceptions_are_counted_where_the_branch_left_it(self):
		self.on_main(excepted("old"))
		self.git("switch", "-q", "main")
		self.write(MODULE, "")
		self.git("commit", "-qam", "drop it")
		self.git("switch", "-q", "branch")
		self.assertPasses()

	def test_a_rule_new_to_the_branch_starts_with_the_exceptions_it_brings(self):
		for name, settings in (("no settings on main", None), ("another rule on main", SETTINGS.replace('"C901", ', ""))):
			with self.subTest(name):
				self.setUp()
				self.on_main(function("old", 16), settings)
				self.write("pyproject.toml", SETTINGS)
				self.write(MODULE, excepted("old"))
				self.assertPasses()
				self.git("add", "-A")
				self.git("commit", "-qm", "the rule's own PR")
				self.git("branch", "-f", "main")
				self.write(MODULE, excepted("old") + excepted("new"))
				self.assertFails("2 exceptions", "main has 1")

	def test_a_main_that_cannot_be_read_fails(self):
		self.on_main("")
		self.assertFails("cannot compare the exceptions with origin/main", base="origin/main")


class SetupRuff(Repo):
	def setUp(self):
		super().setUp()
		self.on_main("")

	def install(self, name: str, data: bytes, pinned: str = "") -> Path:
		with mock.patch.object(setup_ruff, "asset", return_value=name), mock.patch.object(setup_ruff, "download", return_value=data), \
				mock.patch.dict(setup_ruff.SHA256, {name: pinned or hashlib.sha256(data).hexdigest()}):
			return setup_ruff.install(self.repo)

	def archive(self, name: str) -> bytes:
		buf = io.BytesIO()
		if name.endswith(".zip"):
			with zipfile.ZipFile(buf, "w") as z:
				z.writestr(setup_ruff.EXE, b"the binary")
		else:  # Ruff's tarballs keep the binary in a folder, its zips do not
			with tarfile.open(fileobj=buf, mode="w:gz") as t:
				info = tarfile.TarInfo(f"{name.removesuffix('.tar.gz')}/{setup_ruff.EXE}")
				info.size = len(b"the binary")
				t.addfile(info, io.BytesIO(b"the binary"))
		return buf.getvalue()

	def test_one_install_serves_every_workspace(self):
		self.git("worktree", "add", "-q", str(self.tmp / "second"), "main")
		for name in ("ruff-x86_64-pc-windows-msvc.zip", "ruff-x86_64-unknown-linux-musl.tar.gz"):
			with self.subTest(name):
				setup_ruff.path(self.repo).unlink(missing_ok=True)
				target = self.install(name, self.archive(name))
				self.assertEqual(b"the binary", target.read_bytes())
				self.assertEqual(target, setup_ruff.path(self.tmp / "second"))

	def test_a_wrong_checksum_installs_nothing(self):
		name = "ruff-x86_64-pc-windows-msvc.zip"
		with self.assertRaises(SystemExit) as e:
			self.install(name, self.archive(name), pinned="0" * 64)
		self.assertIn("SHA-256", str(e.exception))
		self.assertFalse(setup_ruff.path(self.repo).exists())

	def test_no_ruff_or_another_version_fails_with_the_install_command(self):
		wanted = setup_ruff.path(self.repo)
		other = wanted.parent.with_name("ruff-0.0.1") / wanted.name
		other.parent.mkdir(parents=True)
		other.write_bytes(b"another version")
		out = io.StringIO()
		with contextlib.redirect_stdout(out):
			rc = design_checks.main(self.repo, "main")
		self.assertEqual(1, rc)
		self.assertIn("python tools/dev/setup_ruff.py", out.getvalue())


if __name__ == "__main__":
	if not RUFF.is_file():
		sys.exit(f"needs the pinned Ruff: run `{setup_ruff.SETUP}`")
	unittest.main()
