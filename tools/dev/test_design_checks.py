"""The design checks (design_checks.py, type_checks.py) and the commands that install their Ruff and mypy (setup_ruff.py,
setup_mypy.py), over throwaway repos. Needs the pinned Ruff and mypy, as verify.sh itself does. Run by verify.sh."""
import contextlib
import hashlib
import io
import os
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
import setup_mypy
import setup_ruff

ROOT = Path(__file__).resolve().parents[2]
RUFF = setup_ruff.path(ROOT)
MYPY = setup_mypy.path(ROOT)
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


class Types(Repo):
	WRONG = 'x: int = ""  # type: ignore[assignment]  # a reason\n'

	def check(self, base: str = "main") -> tuple[int, str]:
		out = io.StringIO()
		with contextlib.redirect_stdout(out):
			rc = design_checks.check_types(self.repo, base, MYPY)
		return rc, out.getvalue()

	def test_a_pull_request_s_number_where_an_issue_s_is_expected_fails_with_the_line(self):
		self.write("engine/py/factory/ports.py", (ROOT / "engine/py/factory/ports.py").read_text(encoding="utf-8"))
		self.on_main("")
		self.write("lines/dev/py/line/b.py", "from factory.ports import ChangeId, Tracker\n\n\n"
			"def f(tracker: Tracker, pr: ChangeId) -> None:\n\ttracker.close(pr)\n")
		self.assertFails("b.py:5", '"ChangeId"; expected "ItemId"')

	def test_the_code_for_each_platform_is_checked_on_every_machine(self):
		self.on_main("")
		self.write(MODULE, 'import os\nWINDOWS = os.name == "nt"\nif WINDOWS:\n\timport msvcrt\n\tmsvcrt.locking("", msvcrt.LK_NBLCK, 1)\n'
			'else:\n\timport fcntl\n\tfcntl.flock("", fcntl.LOCK_UN)\n')
		rc, out = self.check()
		self.assertEqual(1, rc)
		windows, linux = sorted(out.splitlines())
		self.assertRegex(windows, r"a\.py:5: .*\(on Windows only\)$")
		self.assertRegex(linux, r"a\.py:8: .*\(on Linux only\)$")

	def test_an_error_that_quotes_text_outside_the_windows_code_page_names_its_line(self):
		self.on_main("")
		self.write(MODULE, "from typing import Literal\nx: Literal['→'] = 'ế'\n")
		self.assertFails("a.py:2", "→")

	def test_a_note_without_an_error_passes(self):
		self.on_main("")
		self.write(MODULE, "def f():\n\tx: int = 1\n")
		self.assertPasses()

	def test_a_settings_file_excepts_nothing(self):
		self.on_main("")
		self.write(MODULE, 'x: int = ""\n')
		self.write("mypy.ini", "[mypy]\nignore_errors = True\n")
		self.assertFails("a.py:1")

	def test_an_ignore_no_longer_needed_fails(self):
		self.on_main(self.WRONG)
		self.assertPasses()
		self.write(MODULE, self.WRONG.replace('""', "1"))
		self.assertFails("a.py:1", "[unused-ignore]")

	def test_one_more_ignore_than_main_fails(self):
		self.on_main(self.WRONG)
		self.write("lines/dev/py/line/b.py", self.WRONG)
		self.assertFails("assignment: 2 exceptions", "main has 1")

	def test_the_first_ignore_fails_when_main_has_none(self):
		self.on_main("")
		self.write(MODULE, self.WRONG)
		self.assertFails("assignment: 1 exception,", "main has 0")

	def test_an_ignore_without_a_reason_or_for_a_whole_file_fails(self):
		self.on_main(self.WRONG)
		for form, code in {
			"no reason": 'x: int = ""  # type: ignore[assignment]\n',
			"after another comment": 'x: int = ""  # a reason # type: ignore[assignment]\n',
			"a whole file": '# mypy: disable-error-code="assignment"\nx: int = ""\n',
		}.items():
			with self.subTest(form):
				self.write(MODULE, code)
				self.assertFails("a.py:1", "# type: ignore[<error code>]  # <reason>")


class SetupMypy(Repo):
	def test_only_a_file_with_the_pinned_checksum_is_installed(self):
		self.on_main("")
		wheel = self.tmp / "x-1-py3-none-any.whl"
		with zipfile.ZipFile(wheel, "w") as z:
			z.writestr("x.py", "")
			z.writestr("x-1.dist-info/METADATA", "Metadata-Version: 2.1\nName: x\nVersion: 1\n")
			z.writestr("x-1.dist-info/WHEEL", "Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n")
			z.writestr("x-1.dist-info/RECORD", "")
		pinned = self.tmp / "requirements.txt"
		with mock.patch.object(setup_mypy, "REQUIREMENTS", pinned):
			pinned.write_text(f"x @ {wheel.as_uri()} --hash=sha256:{'0' * 64}\n", encoding="utf-8")
			tools = setup_mypy.path(self.repo).parent
			with self.assertRaises(SystemExit):
				setup_mypy.install(self.repo)
			self.assertEqual([], list(tools.glob("mypy-*")))
			pinned.write_text(f"x @ {wheel.as_uri()} --hash=sha256:{hashlib.sha256(wheel.read_bytes()).hexdigest()}\n", encoding="utf-8")
			with mock.patch.object(os, "rename", side_effect=OSError("held")), self.assertRaises(SystemExit):
				setup_mypy.install(self.repo)
			self.assertEqual([], list(tools.glob("mypy-*")))
			target = setup_mypy.install(self.repo)
			self.assertTrue((target / "x.py").is_file())
			self.assertEqual([target], list(tools.glob("mypy-*")))

	def test_another_pinned_set_is_not_found_where_the_old_one_is(self):
		self.on_main("")
		other = self.tmp / "requirements.txt"
		other.write_text("mypy==0.0.1\n", encoding="utf-8")
		old = setup_mypy.path(self.repo)
		with mock.patch.object(setup_mypy, "REQUIREMENTS", other):
			self.assertNotEqual(old, setup_mypy.path(self.repo))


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

	def test_no_ruff_or_another_version_and_no_mypy_fail_with_the_install_commands(self):
		wanted = setup_ruff.path(self.repo)
		other = wanted.parent.with_name("ruff-0.0.1") / wanted.name
		other.parent.mkdir(parents=True)
		other.write_bytes(b"another version")
		out = io.StringIO()
		with contextlib.redirect_stdout(out):
			rc = design_checks.main(self.repo, "main")
		self.assertEqual(1, rc)
		self.assertIn("python tools/dev/setup_ruff.py", out.getvalue())
		self.assertIn(setup_mypy.SETUP, out.getvalue())


if __name__ == "__main__":
	if not RUFF.is_file():
		sys.exit(f"needs the pinned Ruff: run `{setup_ruff.SETUP}`")
	if not MYPY.is_dir():
		sys.exit(f"needs the pinned mypy: run `{setup_mypy.SETUP}`")
	unittest.main()
