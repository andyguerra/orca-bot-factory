"""gate (the secret scan before any push, the push, tools/dev/verify.sh, the factory/checks status) over the GitHub fake and a real
checkout with an origin. The secret-scan cases are ported from the old gate-scan-test.sh: each runs the gate once against a
branch with a planted fake secret and then checks the four things that script checked (names in the docstrings, `name: check`).
The marker is built at run time, so this file holds no fake secret itself."""
from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import subprocess
import unittest
from unittest import mock

from factory import host
from factory.errors import Die, Usage
from factory.ports import CheckState
from line import gate, worktree
from linerig import BuilderRig

MARKER = "sk-" + "Q" * 24
LEAK = f'token = "{MARKER}"\n'
RIG: BuilderRig


def setUpModule():
	global RIG
	RIG = BuilderRig()


def tearDownModule():
	RIG.close()


def fake_gitleaks(folder, code: int, report="", err=()) -> str:
	"""A gitleaks that exits with `code` and prints `err` on stderr; `report` goes to stdout only when it is asked for a JSON report
	on stdout (--report-format json and --report-path -), as real gitleaks does. Its `stdin` scan finds nothing. Works as a .cmd on Windows and a shell script elsewhere."""
	folder.mkdir(exist_ok=True)
	(folder / "report.json").write_text(report, encoding="utf-8", newline="")
	if host.WINDOWS:
		path = folder / "gitleaks.cmd"
		lines = ["@echo off", 'if "%1"=="stdin" exit /b 0', *[f"echo {x} 1>&2" for x in err],
			'echo %* | findstr /c:"--report-format json" >nul && echo %* | findstr /c:"--report-path -" >nul && type "%~dp0report.json"',
			f"exit /b {code}"]
		path.write_text("\r\n".join(lines) + "\r\n", encoding="utf-8", newline="")
	else:
		path = folder / "gitleaks"
		lines = ["#!/bin/sh", '[ "$1" = stdin ] && exit 0', *[f"echo '{x}' >&2" for x in err],
			'case "$*" in *"--report-format json"*) case "$*" in *"--report-path -"*) cat "$(dirname "$0")/report.json";; esac;; esac',
			f"exit {code}"]
		path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
		path.chmod(0o755)
	return str(path)


def run_gate(gitleaks: str | None = None):
	"""(exit code, what it printed, the Die message). No scanner on the machine unless `gitleaks` names one."""
	out = io.StringIO()
	why = ""
	try:
		with mock.patch.object(gate, "find_gitleaks", return_value=gitleaks), contextlib.redirect_stdout(out):
			rc = gate.gate(RIG.ctx, RIG.forge, RIG.root)
	except Die as e:
		rc, why = 1, str(e)
	return rc, out.getvalue(), why


def all_gate_logs() -> str:
	return "".join(p.read_text(encoding="utf-8", errors="replace") for p in RIG.ctx.logs.glob("gate-*.log"))


class LeakMixin:
	"""One planted secret, the gate run once. Subclasses plant it (`plant`) and may name a scanner (`gitleaks`)."""
	name = ""
	marker = MARKER  # the planted value no output may hold
	reason = "secret"  # the word after GATE=fail: the gate must give

	@classmethod
	def plant(cls):
		raise NotImplementedError

	@classmethod
	def gitleaks(cls) -> str | None:
		return None

	@classmethod
	def setUpClass(cls):
		RIG.reset()
		RIG.fresh_branch("factory/test", pushed=True)  # pushed: a gate that wrongly passed an earlier case must not redden this one
		cls.plant()
		cls.rc, cls.out, cls.why = run_gate(cls.gitleaks())

	def shortDescription(self):
		doc = self._testMethodDoc
		return f"{self.name}: {doc.strip().splitlines()[0]}" if doc else None

	def test_gate_fails(self):
		"""gate fails"""
		self.assertEqual(1, self.rc, self.why)
		self.assertIn(f"GATE=fail:{self.reason} (not pushed)", self.out)

	def test_no_marker_in_stdout_stderr(self):
		"""no marker in stdout/stderr"""
		self.assertNotIn(self.marker, self.out + self.why)

	def test_no_marker_in_the_log(self):
		"""no marker in the log"""
		self.assertNotIn(self.marker, all_gate_logs())

	def test_remote_untouched(self):
		"""remote untouched"""
		self.assertFalse(RIG.remote_has("factory/test"))
		self.assertEqual({}, RIG.gh.statuses)


class FallbackSecret(LeakMixin, unittest.TestCase):
	name = "fallback/secret"

	@classmethod
	def plant(cls):
		RIG.commit("leak.txt", LEAK, "leak")

	def test_the_log_says_pattern_match_and_the_run_log_fail_secret(self):
		self.assertIn("secret found (pattern match; content not recorded)", all_gate_logs())
		self.assertIn("GATE=fail:secret (not pushed) LOG=", self.out)
		(line,) = [r for r in RIG.runs() if r["result"] == "fail:secret"]
		self.assertEqual(("gate", "failed"), (line["station"], line["outcome"]))


class FallbackError(LeakMixin, unittest.TestCase):
	name = "fallback/error"
	reason = "scanner"

	@classmethod
	def plant(cls):
		RIG.commit("leak.txt", LEAK, "leak")
		RIG.git("remote", "set-url", "origin", (RIG.repo.tmp / "missing.git").as_posix())

	@classmethod
	def tearDownClass(cls):
		RIG.git("remote", "set-url", "origin", RIG.remote.as_posix())

	def test_it_is_a_scanner_error_not_a_secret(self):
		self.assertIn("GATE=fail:scanner (not pushed)", self.out)
		self.assertIn("scanner error: could not fetch origin/main", self.out)


class GitleaksSecret(LeakMixin, unittest.TestCase):
	name = "gitleaks/secret"

	@classmethod
	def plant(cls):
		RIG.commit("leak.txt", LEAK, "leak")

	@classmethod
	def gitleaks(cls):
		# Match holds the planted value unmasked, as real gitleaks' report does; the decoy on stderr must not be read. The second
		# file name holds a line separator (U+2028) that would print a "Commit:" line gitleaks never wrote.
		found = {"RuleID": "generic", "File": "leak.txt", "Commit": "abc1234", "Match": LEAK.strip()}
		odd = {**found, "File": "a\u2028Commit:      deadbee.txt"}
		return fake_gitleaks(RIG.repo.tmp / "fakebin", 1, json.dumps([found, found, odd]), err=["File: decoy.txt"])

	def test_only_the_masked_facts_are_kept_once_per_finding(self):
		log = all_gate_logs()
		self.assertIn("RuleID:      generic\nFile:        leak.txt\nCommit:      abc1234\n", log)
		self.assertEqual(2, self.out.count("RuleID:"))
		self.assertNotIn("decoy", self.out + all_gate_logs())

	def test_a_file_name_cannot_split_a_printed_line(self):
		self.assertIn("File:        a?Commit:      deadbee.txt\n", all_gate_logs())
		self.assertEqual({"Commit:      abc1234"}, {x for x in self.out.splitlines() if x.startswith("Commit:")})


class GitleaksNoReport(LeakMixin, unittest.TestCase):
	name = "gitleaks/no-report"
	reason = "scanner"

	@classmethod
	def plant(cls):
		RIG.commit("leak.txt", LEAK, "leak")

	@classmethod
	def gitleaks(cls):
		return fake_gitleaks(RIG.repo.tmp / "fakebin", 1, "not json")

	def test_exit_1_without_a_readable_report_is_a_scanner_error(self):
		self.assertIn("GATE=fail:scanner (not pushed)", self.out)
		self.assertIn("scanner error: gitleaks printed no readable report", self.out)


class GitleaksError(LeakMixin, unittest.TestCase):
	reason = "scanner"
	name = "gitleaks/error"

	@classmethod
	def plant(cls):
		RIG.commit("leak.txt", LEAK, "leak")

	@classmethod
	def gitleaks(cls):
		return fake_gitleaks(RIG.repo.tmp / "fakebin", 2, err=[f"boom {MARKER}"])

	def test_it_is_a_scanner_error(self):
		self.assertIn("GATE=fail:scanner (not pushed)", self.out)
		self.assertIn("scanner error: gitleaks exited 2", self.out)


class GitleaksLogOptsRefused(LeakMixin, unittest.TestCase):
	"""A gitleaks that finds nothing proves nothing when git refuses the log options it was given (#65)."""
	name = "gitleaks/log-opts-refused"
	reason = "scanner"

	@classmethod
	def plant(cls):
		RIG.commit("leak.txt", LEAK, "leak")
		cls.patch = mock.patch.object(gate, "GITLEAKS_LOG_OPTS", ("--no-such-log-option",))
		cls.patch.start()
		cls.addClassCleanup(cls.patch.stop)

	@classmethod
	def gitleaks(cls):
		return fake_gitleaks(RIG.repo.tmp / "fakebin", 0)

	def test_it_is_a_scanner_error(self):
		self.assertIn("GATE=fail:scanner (not pushed)", self.out)
		self.assertIn("scanner error: git does not accept the log options", self.out)


class GitleaksGitDirRefused(LeakMixin, unittest.TestCase):
	"""The log options are tried on git in the folder gitleaks is given: git may accept the checkout and refuse that folder."""
	name = "gitleaks/git-dir-refused"
	reason = "scanner"

	@classmethod
	def plant(cls):
		RIG.commit("leak.txt", LEAK, "leak")
		# Git's own test switch: every folder counts as another user's, so git only runs in those safe.directory lists.
		# The empty entry first clears the machine's own list (GitHub's Linux runners allow every folder).
		config = RIG.repo.tmp / "safe.gitconfig"
		config.write_text("[safe]\n\tdirectory =\n" + "".join(f"\tdirectory = {x.resolve().as_posix()}\n" for x in (RIG.root, RIG.remote)), encoding="utf-8")
		patch = mock.patch.dict(os.environ, {"GIT_TEST_ASSUME_DIFFERENT_OWNER": "1", "GIT_CONFIG_GLOBAL": str(config)})
		patch.start()
		cls.addClassCleanup(patch.stop)

	@classmethod
	def gitleaks(cls):
		return fake_gitleaks(RIG.repo.tmp / "fakebin", 0)

	def test_it_is_the_log_options_check_that_fails(self):
		self.assertIn("scanner error: git does not accept the log options", self.out)


REAL_GITLEAKS = shutil.which("gitleaks")
# Built in pieces so this file holds no key-shaped literal.
REAL_KEY = "AKIA" + "QYLPMN5HHHFPZAM2"


# CI sets this: a missing gitleaks there is a broken install, so the real-gitleaks tests fail instead of skipping.
REQUIRE_GITLEAKS = bool(os.environ.get("FACTORY_REQUIRE_GITLEAKS"))


@unittest.skipUnless(REAL_GITLEAKS or REQUIRE_GITLEAKS, "real gitleaks is not on PATH")
class RealGitleaksMerge(LeakMixin, unittest.TestCase):
	"""Real gitleaks must see a secret only a merge commit adds, also when a later commit removes it (#45)."""
	name = "gitleaks/merge-removed"
	marker = REAL_KEY

	@classmethod
	def gitleaks(cls):
		if not REAL_GITLEAKS:
			raise AssertionError("FACTORY_REQUIRE_GITLEAKS is set but gitleaks is not on PATH")
		return REAL_GITLEAKS

	@classmethod
	def plant(cls):
		RIG.git("checkout", "-q", "-f", "-B", "side3", "main")
		RIG.commit("side3.txt", "side3\n", "side3")
		RIG.git("checkout", "-q", "factory/test")
		RIG.git("merge", "-q", "--no-ff", "--no-commit", "side3")
		RIG.commit("evil3.txt", f'aws_key = "{REAL_KEY}"\n', "merge3")
		RIG.git("rm", "-q", "evil3.txt")
		RIG.git("commit", "-q", "-m", "remove")


class RealGitleaksOwn(LeakMixin):
	"""The gitleaks scan runs with the factory's own settings, not the branch's (GHSA-6mwg-55mf-873w)."""
	marker = REAL_KEY

	gitleaks = RealGitleaksMerge.gitleaks


@unittest.skipUnless(REAL_GITLEAKS or REQUIRE_GITLEAKS, "real gitleaks is not on PATH")
class RealGitleaksInlineAllow(RealGitleaksOwn, unittest.TestCase):
	name = "gitleaks/inline allow"

	@classmethod
	def plant(cls):
		RIG.commit("b.txt", f'aws_key = "{REAL_KEY}" # gitleaks:allow\n', "b")


@unittest.skipUnless(REAL_GITLEAKS or REQUIRE_GITLEAKS, "real gitleaks is not on PATH")
class RealGitleaksBranchConfig(RealGitleaksOwn, unittest.TestCase):
	name = "gitleaks/branch config"

	@classmethod
	def plant(cls):
		RIG.commit(".gitleaks.toml", "[allowlist]\npaths = ['c.txt']\n", "config")
		RIG.commit("c.txt", f'aws_key = "{REAL_KEY}"\n', "c")


@unittest.skipUnless(REAL_GITLEAKS or REQUIRE_GITLEAKS, "real gitleaks is not on PATH")
class RealGitleaksBranchIgnoreFile(RealGitleaksOwn, unittest.TestCase):
	name = "gitleaks/branch ignore file"

	@classmethod
	def plant(cls):
		sha = RIG.commit("d.txt", f'aws_key = "{REAL_KEY}"\n', "d")
		RIG.commit(".gitleaksignore", f"{sha}:d.txt:aws-access-token:1\n", "ignore")


@unittest.skipUnless(REAL_GITLEAKS or REQUIRE_GITLEAKS, "real gitleaks is not on PATH")
class RealGitleaksUntrackedIgnoreFile(RealGitleaksOwn, unittest.TestCase):
	name = "gitleaks/untracked ignore file"

	@classmethod
	def plant(cls):
		sha = RIG.commit("d.txt", f'aws_key = "{REAL_KEY}"\n', "d")
		ignore = RIG.root / ".gitleaksignore"
		cls.addClassCleanup(ignore.unlink)  # untracked: the next case's `git add -A` would commit it
		ignore.write_text(f"{sha}:d.txt:aws-access-token:1\n", encoding="utf-8")


@unittest.skipUnless(REAL_GITLEAKS or REQUIRE_GITLEAKS, "real gitleaks is not on PATH")
class RealGitleaksBranchAttributes(RealGitleaksOwn, unittest.TestCase):
	name = "gitleaks/branch attributes"

	@classmethod
	def plant(cls):
		RIG.commit(".gitattributes", "d.txt -diff\n", "attributes")
		RIG.commit("d.txt", f'aws_key = "{REAL_KEY}"\n', "d")


@unittest.skipUnless(REAL_GITLEAKS or REQUIRE_GITLEAKS, "real gitleaks is not on PATH")
class RealGitleaksEveryPath(RealGitleaksOwn, unittest.TestCase):
	"""Every file is scanned whatever its name, and the log names each one with its own commit."""
	name = "gitleaks/every path"
	paths = ("go.sum", "package-lock.json", "yarn.lock", "node_modules/x.txt", "x.png", "x.pdf")

	@classmethod
	def plant(cls):
		generic = "api_token = " + "Zx9qT4mKp7LwB2vN8rJd5hYc3G"
		cls.commits = {p: RIG.commit(p, f'first line\naws_key = "{REAL_KEY}"\n{generic}\n', p) for p in cls.paths}
		# Git lists the newest commit first: a file that gives the scanned lines the start of a tar archive (its mark at byte 257,
		# after a blank line), then enough lines for gitleaks to read the rest in several chunks.
		RIG.commit("a.bin", b"a" * 256 + b"ustar\0\n" + b"line\n" * 50_000, "a")

	def test_the_log_names_each_file_and_commit(self):
		log = all_gate_logs()
		for path, commit in self.commits.items():
			with self.subTest(path):
				self.assertIn(f"RuleID:      aws-access-token\nFile:        {path}\nCommit:      {commit}\n", log)
				self.assertIn(f"RuleID:      generic-api-key\nFile:        {path}\nCommit:      {commit}\n", log)


@unittest.skipUnless(REAL_GITLEAKS or REQUIRE_GITLEAKS, "real gitleaks is not on PATH")
class RealGitleaksTextconv(RealGitleaksOwn, unittest.TestCase):
	name = "gitleaks/textconv"

	@classmethod
	def plant(cls):
		RIG.git("config", "diff.other.textconv", "echo other #")
		cls.addClassCleanup(RIG.git, "config", "--remove-section", "diff.other")
		attributes = RIG.root / ".git/info/attributes"
		attributes.parent.mkdir(exist_ok=True)
		attributes.write_text("d.txt diff=other\n", encoding="utf-8")
		cls.addClassCleanup(attributes.unlink)
		RIG.commit("d.txt", f'aws_key = "{REAL_KEY}"\n', "d")


@unittest.skipUnless(REAL_GITLEAKS or REQUIRE_GITLEAKS, "real gitleaks is not on PATH")
class RealGitleaksBinaryFile(RealGitleaksOwn, unittest.TestCase):
	name = "gitleaks/binary file"

	@classmethod
	def plant(cls):
		RIG.commit("d.dat", f'aws_key = "{REAL_KEY}"\n\0\n', "d")


@unittest.skipUnless(REAL_GITLEAKS or REQUIRE_GITLEAKS, "real gitleaks is not on PATH")
class RealGitleaksRootCommit(RealGitleaksOwn, unittest.TestCase):
	name = "gitleaks/root commit"

	@classmethod
	def plant(cls):
		RIG.git("config", "log.showRoot", "false")
		cls.addClassCleanup(RIG.git, "config", "--unset", "log.showRoot")
		RIG.git("checkout", "-q", "--orphan", "other-root")
		RIG.commit("d.txt", f'aws_key = "{REAL_KEY}"\n', "d")
		RIG.git("checkout", "-q", "-f", "factory/test")
		RIG.git("merge", "-q", "--allow-unrelated-histories", "-s", "ours", "-m", "merge", "other-root")


class GitleaksIgnoreFileInGitDir(LeakMixin, unittest.TestCase):
	name = "gitleaks/ignore file in the git directory"
	reason = "scanner"

	@classmethod
	def plant(cls):
		RIG.commit("leak.txt", LEAK, "leak")
		ignore = RIG.root / ".git/.gitleaksignore"
		ignore.write_text("", encoding="utf-8")
		cls.addClassCleanup(ignore.unlink)

	@classmethod
	def gitleaks(cls):
		return fake_gitleaks(RIG.repo.tmp / "fakebin", 0)

	def test_the_log_names_the_file(self):
		self.assertIn("scanner error: the git directory holds a .gitleaksignore file", self.out)


@unittest.skipUnless(REAL_GITLEAKS or REQUIRE_GITLEAKS, "real gitleaks is not on PATH")
class RealGitleaksCleanBranch(unittest.TestCase):
	def test_a_clean_branch_is_clean(self):
		if not REAL_GITLEAKS:
			raise AssertionError("FACTORY_REQUIRE_GITLEAKS is set but gitleaks is not on PATH")
		RIG.reset()
		RIG.fresh_branch("factory/test")
		RIG.commit("e.txt", "nothing secret here\n", "e")
		self.assertEqual(0, gate.scan_secrets(RIG.root, "main", REAL_GITLEAKS)[0])

	def test_ordinary_lock_files_and_images_are_clean(self):
		RIG.reset()
		RIG.fresh_branch("factory/test")
		# A public module's checksum, which the generic rule matches; in pieces so that it does not match here.
		RIG.commit("go.sum", "golang.org/x/oauth2 v0.37.0 h1:" + "JUlcxA8oAtauLfiH8FX2/FkAWHAdi0QtGCGc+hofE98=\n", "sums")
		RIG.commit("gradle/verification-metadata.xml", '<trusted-key id="' + '0057FBD7F284A1C1B4F1E891EE6E41E5483F557D" group="org.example"/>\n', "keys")
		RIG.commit("package-lock.json", json.dumps({"packages": {"node_modules/js-tokens": {"version": "4.0.0",
			"resolved": "https://registry.npmjs.org/js-tokens/-/js-tokens-4.0.0.tgz", "integrity": "sha512-" + "RdJUflcE3cUzKiMqQgsCu06" * 3 + "=="}}}, indent=2), "lock")
		RIG.commit("x.png", b"\x89PNG\r\n\x1a\n" + bytes(range(256)) * 40, "image")
		self.assertEqual((0, ["== secret scan (before push)"]), gate.scan_secrets(RIG.root, "main", RealGitleaksMerge.gitleaks()))

	def test_a_branch_that_only_removes_a_key_is_clean(self):
		RIG.reset()
		main = RIG.git("rev-parse", "main").strip()
		self.addCleanup(RIG.git, "push", "-q", "-f", "origin", "main")
		self.addCleanup(RIG.git, "checkout", "-q", "-f", "-B", "main", main)
		RIG.git("checkout", "-q", "-f", "main")
		RIG.commit("yarn.lock", f'aws_key = "{REAL_KEY}"\nkept\n', "key on main")
		RIG.git("push", "-q", "origin", "main")
		RIG.fresh_branch("factory/test")
		RIG.commit("yarn.lock", "kept\n", "remove")
		self.assertEqual(0, gate.scan_secrets(RIG.root, "main", RealGitleaksMerge.gitleaks())[0])


@unittest.skipUnless(REAL_GITLEAKS or REQUIRE_GITLEAKS, "real gitleaks is not on PATH")
class RealGitleaksLinkedWorktree(unittest.TestCase):
	def test_a_bot_run_s_linked_worktree_is_scanned(self):
		RIG.reset()
		RIG.fresh_branch("factory/test")
		sha = RIG.commit("d.txt", f'aws_key = "{REAL_KEY}"\n', "d")
		RIG.commit(".gitleaksignore", f"{sha}:d.txt:aws-access-token:1\n", "ignore")
		linked = RIG.repo.tmp / "linked"
		RIG.git("worktree", "add", "-q", "--detach", str(linked), "factory/test")
		self.addCleanup(RIG.git, "worktree", "remove", "--force", str(linked))
		self.assertEqual(1, gate.scan_secrets(linked, "main", RealGitleaksMerge.gitleaks())[0])


@unittest.skipUnless(REAL_GITLEAKS, "real gitleaks is not on PATH")
class RealGitleaksSecret(LeakMixin, unittest.TestCase):
	"""Real gitleaks: the log of a found secret names its rule, file and commit, never the value, even when a committed line
	copies gitleaks' own label format and sits in the same match as the key."""
	name = "gitleaks/real-secret"
	marker = REAL_KEY

	@classmethod
	def gitleaks(cls):
		return REAL_GITLEAKS

	@classmethod
	def plant(cls):
		# The curl-auth-header rule matches all three lines; line 2 starts at column 0 like a gitleaks label.
		token = "Zx9qT4mKp7" + "LwB2vN8rJd5hYc3G"
		RIG.commit("a.sh", f'curl https://example.test/api \\\nFile: aws_key={REAL_KEY} \\\n  -H "Authorization: Bearer {token}"\n', "leak")

	def test_the_run_names_the_rule_file_and_commit(self):
		sha = worktree.head(RIG.root)[:7]
		self.assertRegex(self.out, r"(?m)^RuleID:\s+\S+")
		self.assertRegex(self.out, r"(?m)^File:\s+a\.sh$")
		self.assertRegex(self.out, rf"(?m)^Commit:\s+{sha}")


class FallbackLargeDiff(LeakMixin, unittest.TestCase):
	"""The marker on the first line, then over 64 KB of added lines (grep -q in a pipe once missed it through SIGPIPE)."""
	name = "fallback/large diff"

	@classmethod
	def plant(cls):
		lines = [LEAK] + [f"added line number {i}, long enough to overflow the pipe buffer\n" for i in range(2000)]
		RIG.commit("big.txt", "".join(lines), "big")


class FallbackMergeCommit(LeakMixin, unittest.TestCase):
	"""The marker only lives in a merge commit (git log -p skips merge diffs by default)."""
	name = "fallback/merge"

	@classmethod
	def plant(cls):
		RIG.git("checkout", "-q", "-f", "-B", "side", "main")
		RIG.commit("side.txt", "side\n", "side")
		RIG.git("checkout", "-q", "factory/test")
		RIG.git("merge", "-q", "--no-ff", "--no-commit", "side")
		RIG.commit("evil.txt", LEAK, "merge")


class FallbackMergeThenRemoved(LeakMixin, unittest.TestCase):
	"""The marker added in a merge commit and removed in a later commit: the combined diff with the base no longer shows it."""
	name = "fallback/merge-removed"

	@classmethod
	def plant(cls):
		RIG.git("checkout", "-q", "-f", "-B", "side2", "main")
		RIG.commit("side2.txt", "side2\n", "side2")
		RIG.git("checkout", "-q", "factory/test")
		RIG.git("merge", "-q", "--no-ff", "--no-commit", "side2")
		RIG.commit("evil2.txt", LEAK, "merge2")
		RIG.git("rm", "-q", "evil2.txt")
		RIG.git("commit", "-q", "-m", "remove")


class FallbackOctopusMergeThenRemoved(LeakMixin, unittest.TestCase):
	"""The marker added in a merge of two side branches at once and removed in a later commit (git prints no remerge
	diff for a merge with three or more parents)."""
	name = "fallback/octopus-removed"

	@classmethod
	def plant(cls):
		RIG.git("checkout", "-q", "-f", "-B", "side3", "main")
		RIG.commit("side3.txt", "side3\n", "side3")
		RIG.git("checkout", "-q", "-f", "-B", "side4", "main")
		RIG.commit("side4.txt", "side4\n", "side4")
		RIG.git("checkout", "-q", "factory/test")
		RIG.git("merge", "-q", "--no-ff", "--no-commit", "side3", "side4")
		RIG.commit("evil3.txt", LEAK, "octopus")
		RIG.git("rm", "-q", "evil3.txt")
		RIG.git("commit", "-q", "-m", "remove")


class FallbackMergeOfOlderHistory(unittest.TestCase):
	"""A merge of a history that forked before main gained a pattern match (an upstream merge, #36): the merge is shown
	as a remerge diff, so main's own match is not replayed and the gate passes."""

	@classmethod
	def setUpClass(cls):
		RIG.reset()
		cls.main = RIG.git("rev-parse", "main").strip()
		RIG.git("checkout", "-q", "-f", "main")
		fork = RIG.commit("fixture.txt", "head\nmiddle\n", "fixture")
		RIG.commit("fixture.txt", "head\nmiddle\n" + LEAK, "fixture gains a pattern match")
		RIG.git("push", "-q", "origin", "main")
		RIG.git("checkout", "-q", "-f", "-B", "upstream", fork)
		RIG.commit("fixture.txt", "Head\nmiddle\n", "upstream touches the fixture")
		RIG.fresh_branch("factory/test-upstream", pushed=True)
		RIG.git("merge", "-q", "--no-ff", "-m", "merge upstream", "upstream")
		cls.rc, cls.out, cls.why = run_gate()

	@classmethod
	def tearDownClass(cls):
		RIG.git("checkout", "-q", "-f", "-B", "main", cls.main)
		RIG.git("push", "-q", "-f", "origin", "main")

	def test_gate_passes_and_pushes(self):
		self.assertEqual((0, ""), (self.rc, self.why), self.out)
		self.assertTrue(RIG.remote_has("factory/test-upstream"))


class FallbackMergeOfBase(unittest.TestCase):
	"""Main gained a pattern match after the branch forked and the branch merges it in (#42): the merge brings nothing
	of its own, so the gate passes."""

	@classmethod
	def setUpClass(cls):
		RIG.reset()
		cls.main = RIG.git("rev-parse", "main").strip()
		RIG.fresh_branch("factory/test-base", pushed=True)
		RIG.commit("mine.txt", "mine\n", "branch work")
		RIG.git("checkout", "-q", "-f", "main")
		RIG.commit("fixture.txt", LEAK, "main gains a pattern match")
		RIG.git("push", "-q", "origin", "main")
		RIG.git("checkout", "-q", "factory/test-base")
		RIG.git("merge", "-q", "--no-ff", "-m", "merge main", "origin/main")
		cls.rc, cls.out, cls.why = run_gate()

	@classmethod
	def tearDownClass(cls):
		RIG.git("checkout", "-q", "-f", "-B", "main", cls.main)
		RIG.git("push", "-q", "-f", "origin", "main")

	def test_gate_passes_and_pushes(self):
		self.assertEqual((0, ""), (self.rc, self.why), self.out)
		self.assertTrue(RIG.remote_has("factory/test-base"))


class FallbackRemovedLater(LeakMixin, unittest.TestCase):
	"""The marker added in one commit and removed in the next: every commit is scanned, not only the final diff."""
	name = "fallback/removed later"

	@classmethod
	def plant(cls):
		RIG.commit("oops.txt", LEAK, "oops")
		RIG.git("rm", "-q", "oops.txt")
		RIG.git("commit", "-q", "-m", "remove it")


class FallbackOddByte(LeakMixin, unittest.TestCase):
	"""The marker after a non-UTF-8 byte on the same line (a scan that reads text drops the line)."""
	name = "fallback/odd byte"

	@classmethod
	def plant(cls):
		RIG.commit("bin.txt", b"\xff" + LEAK.encode(), "bin")


class FallbackBinaryFile(LeakMixin, unittest.TestCase):
	"""The marker in a file git treats as binary (a NUL byte first; plain git prints only "Binary files differ")."""
	name = "fallback/binary file"

	@classmethod
	def plant(cls):
		RIG.commit("blob.bin", b"x\0y\n" + LEAK.encode(), "blob")


class FallbackForcedColour(LeakMixin, unittest.TestCase):
	"""color.ui=always in the repo config (every added line would start with an escape, not a plus)."""
	name = "fallback/forced colour"

	@classmethod
	def plant(cls):
		RIG.git("config", "color.ui", "always")
		RIG.commit("c.txt", LEAK, "c")

	@classmethod
	def tearDownClass(cls):
		RIG.git("config", "--unset", "color.ui")


class FallbackTextconv(LeakMixin, unittest.TestCase):
	"""A textconv driver (prints nothing) on *.dat; the marker is added and removed, so only the history scan can see it."""
	name = "fallback/textconv"

	@classmethod
	def plant(cls):
		RIG.git("config", "diff.hide.textconv", "true")
		RIG.commit(".gitattributes", "*.dat diff=hide\n", "attributes")
		RIG.commit("k.dat", LEAK, "k")
		RIG.git("rm", "-q", "k.dat")
		RIG.git("commit", "-q", "-m", "remove it")

	@classmethod
	def tearDownClass(cls):
		RIG.git("config", "--unset", "diff.hide.textconv")


class FallbackExternalDiff(LeakMixin, unittest.TestCase):
	"""diff.external prints nothing: `git diff` would use it, so the marker (kept in the final diff) must still be seen."""
	name = "fallback/external diff"

	@classmethod
	def plant(cls):
		RIG.git("config", "diff.external", "true")
		RIG.commit("e.txt", LEAK, "e")

	@classmethod
	def tearDownClass(cls):
		RIG.git("config", "--unset", "diff.external")


class FallbackRootCommit(LeakMixin, unittest.TestCase):
	"""log.showRoot=false and the marker added in an unrelated root commit, removed in its next one, the history merged in."""
	name = "fallback/root commit"

	@classmethod
	def plant(cls):
		RIG.git("config", "log.showRoot", "false")
		RIG.git("checkout", "-q", "-f", "--orphan", "unrelated")
		RIG.git("rm", "-rf", "-q", ".")
		RIG.commit("root.txt", LEAK, "root")
		RIG.git("rm", "-q", "root.txt")
		RIG.git("commit", "-q", "-m", "remove it")
		RIG.git("checkout", "-q", "-f", "factory/test")
		RIG.git("merge", "-q", "--no-ff", "--allow-unrelated-histories", "-m", "merge unrelated", "unrelated")

	@classmethod
	def tearDownClass(cls):
		RIG.git("config", "--unset", "log.showRoot")


class FallbackOptionsOnBothCommands(unittest.TestCase):
	"""Each git command of the scan (both logs and the diff) gets every pinned option: one that keeps them hides nothing from the other."""

	def test_log_and_diff_both_pass_the_options(self):
		RIG.reset()
		RIG.fresh_branch("factory/test", pushed=True)
		seen = []
		real = gate._git_bytes
		with mock.patch.object(gate, "_git_bytes", side_effect=lambda repo, *a: (seen.append(a), real(repo, *a))[1]):
			gate.scan_secrets(RIG.root, "main", None)
		self.assertEqual(["log", "log", "diff"], [a[0] for a in seen])
		for a in seen:
			for opt in ("--text", "--no-color", "--no-ext-diff", "--no-textconv"):
				self.assertIn(opt, a)
		self.assertIn("--root", seen[0])


class FallbackOtherPatterns(unittest.TestCase):
	"""The other shapes the fallback scan stops: an AWS key id, a private key block, a quoted api_key."""

	def stopped(self, line: str) -> bool:
		RIG.reset()
		RIG.fresh_branch("factory/test-patterns", pushed=True)
		RIG.commit("p.txt", line + "\n", "p")
		return run_gate()[0] == 1 and not RIG.remote_has("factory/test-patterns")

	def test_each_pattern(self):
		for line in ("id = AKIA" + "A" * 16, "-----BEGIN RSA PRIVATE KEY-----", 'API_KEY: "' + "x1" * 10 + '"',
				'password = "' + "z" * 16 + '"'):
			with self.subTest(line=line[:12]):
				self.assertTrue(self.stopped(line))


class CleanBranch(unittest.TestCase):
	"""A branch with nothing in it the scan stops passes: it is pushed, the status goes pending, then success."""

	@classmethod
	def setUpClass(cls):
		RIG.reset()
		RIG.fresh_branch("factory/test-clean", pushed=True)
		# Lines that look a little like secrets but are not: a short value and a lookup.
		cls.sha = RIG.commit("clean.txt", 'token = "short"\napi_key = os.environ["X"]\n', "clean")
		cls.rc, cls.out, cls.why = run_gate()

	def test_clean_branch_gate_passes(self):
		"""7. clean branch: gate passes"""
		self.assertEqual((0, ""), (self.rc, self.why))
		self.assertTrue(self.out.startswith("GATE=pass LOG="), self.out)

	def test_clean_branch_remote_has_the_branch(self):
		"""7. clean branch: remote has the branch"""
		self.assertTrue(RIG.remote_has("factory/test-clean"))

	def test_the_status_goes_pending_then_success_on_the_exact_commit(self):
		rows = [(s["state"], s["context"]) for s in RIG.gh.statuses[self.sha]]
		self.assertEqual([("pending", "factory/checks"), ("success", "factory/checks")], rows)
		self.assertEqual("verify.sh running on the machine", RIG.gh.statuses[self.sha][0]["description"])
		self.assertEqual(f"verify.sh green · log gate-{self.sha[:12]}.log", RIG.gh.statuses[self.sha][1]["description"])

	def test_open_pr_sees_the_green_status(self):
		self.assertEqual(CheckState.SUCCESS, RIG.forge.check(self.sha))

	def test_the_log_holds_the_scan_then_the_verify_run_and_the_run_log_says_pass(self):
		log = (RIG.ctx.logs / f"gate-{self.sha[:12]}.log").read_text(encoding="utf-8")
		self.assertTrue(log.startswith("== secret scan (before push)\n== tools/dev/verify.sh\n"), log)
		(line,) = [r for r in RIG.runs() if r["station"] == "gate"]
		self.assertEqual((self.sha, "pass"), (line["ref"], line["result"]))


class VerifyFailsTest(unittest.TestCase):
	@classmethod
	def setUpClass(cls):
		RIG.reset()
		RIG.fresh_branch("factory/test-fail", pushed=True)
		cls.sha = RIG.commit("tools/dev/verify.sh", "#!/bin/sh\necho verify-said-boom\necho and-on-stderr >&2\nexit 3\n", "a verify that fails")
		cls.rc, cls.out, cls.why = run_gate()

	def test_the_gate_fails_with_the_log_name_and_the_tail(self):
		self.assertEqual(1, self.rc, self.why)
		self.assertIn("GATE=fail:verify LOG=", self.out)
		self.assertIn("verify-said-boom", self.out)

	def test_both_streams_are_in_the_log_in_order(self):
		log = next(RIG.ctx.logs.glob(f"gate-{self.sha[:12]}-fail-*.log")).read_text(encoding="utf-8")
		self.assertLess(log.index("verify-said-boom"), log.index("and-on-stderr"))

	def test_the_branch_was_pushed_and_the_status_is_failure_naming_the_kept_log(self):
		self.assertTrue(RIG.remote_has("factory/test-fail"))
		rows = RIG.gh.statuses[self.sha]
		self.assertEqual(["pending", "failure"], [s["state"] for s in rows])
		kept = next(RIG.ctx.logs.glob(f"gate-{self.sha[:12]}-fail-*.log"))
		self.assertEqual(f"failed: verify · log {kept.name}", rows[1]["description"])

	def test_the_run_log_says_fail_verify_with_the_kept_log(self):
		(line,) = [r for r in RIG.runs() if r["station"] == "gate"]
		self.assertEqual(("fail:verify", "failed"), (line["result"], line["outcome"]))
		self.assertIn("-fail-", line["note"])


class KeepFailLogsTest(unittest.TestCase):
	def test_the_newest_20_failure_logs_are_kept(self):
		"""keep-fail-log: copy the log to its own file and keep the newest 20"""
		RIG.reset()
		logs = RIG.ctx.logs
		for p in logs.glob("gate-*-fail-*.log"):
			p.unlink()
		for i in range(25):
			p = logs / f"gate-{i:012d}-fail-20260101T0000{i:02d}Z.log"
			p.write_text("old\n", encoding="utf-8")
			os.utime(p, (1_700_000_000 + i, 1_700_000_000 + i))
		log = logs / "gate-abcdef123456.log"
		log.write_text("this run\n", encoding="utf-8")
		kept = gate.keep_fail_log(RIG.ctx, log)
		left = sorted(p.name for p in logs.glob("gate-*-fail-*.log"))
		self.assertEqual(20, len(left))
		self.assertIn(kept.name, left)
		self.assertEqual("this run\n", kept.read_text(encoding="utf-8"))
		self.assertTrue(kept.name.startswith("gate-abcdef123456-fail-"))
		self.assertNotIn("gate-000000000000-fail-20260101T000000Z.log", left)   # the oldest went
		self.assertIn("gate-000000000024-fail-20260101T000024Z.log", left)      # the newest old one stayed
		self.assertTrue(log.exists())                                           # the run's own log is not rotated


class RefusalsTest(unittest.TestCase):
	def setUp(self):
		RIG.reset()

	def test_not_on_the_base_branch(self):
		RIG.git("checkout", "-q", "-f", "main")
		rc, _, why = run_gate()
		self.assertEqual(1, rc)
		self.assertIn("do not run the gate on main", why)
		self.assertEqual({}, RIG.gh.statuses)

	def test_not_with_uncommitted_changes(self):
		RIG.fresh_branch("factory/test-dirty")
		sha = RIG.commit("d.txt", "d\n", "d")
		RIG.write("d.txt", "changed\n")
		rc, _, why = run_gate()
		self.assertEqual((1, "uncommitted changes"), (rc, why))
		self.assertFalse(RIG.remote_has("factory/test-dirty"))
		self.assertNotIn(sha, RIG.gh.statuses)

	def test_a_push_that_fails_stops_before_any_status_and_says_why(self):
		RIG.fresh_branch("factory/test-nopush")
		RIG.commit("n.txt", "n\n", "n")
		with mock.patch.object(gate.host, "git", side_effect=self.fail_push(gate.host.git)):
			rc, _, why = run_gate()
		self.assertEqual(1, rc)
		self.assertIn("could not push factory/test-nopush", why)
		self.assertEqual({}, RIG.gh.statuses)

	@staticmethod
	def fail_push(real):
		def git(repo, *args, **kw):
			if args[:1] == ("push",):
				return subprocess.CompletedProcess(["git", *args], 1, "", "remote: rejected")
			return real(repo, *args, **kw)
		return git

	def test_a_status_the_forge_refuses_is_an_error_not_a_pass(self):
		RIG.fresh_branch("factory/test-refused", pushed=True)
		RIG.commit("r.txt", "r\n", "r")
		RIG.gh.fail("POST", "statuses", 500)
		rc, _, why = run_gate()
		self.assertEqual(1, rc)
		self.assertIn("could not write the gate status", why)

	def test_a_gate_command_takes_no_arguments(self):
		with self.assertRaises(Usage):
			gate.run(RIG.ctx, RIG.tracker, RIG.forge, ["x"])


if __name__ == "__main__":
	unittest.main()
