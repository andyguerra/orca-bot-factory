"""gate (the secret scan before any push, the push, tools/dev/verify.sh, the factory/checks status) over the GitHub fake and a real
checkout with an origin. The secret-scan cases are ported from the old gate-scan-test.sh: each runs the gate once against a
branch with a planted fake secret and then checks the four things that script checked (names in the docstrings, `name: check`).
The marker is built at run time, so this file holds no fake secret itself."""
from __future__ import annotations

import contextlib
import functools
import io
import json
import math
import os
import random
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

from factory import cleanup, host
from factory.cli import FACTORY_DIR
from factory.errors import Die, Usage
from factory.ports import CheckState
from fakes import FakeOrca
from line import escalate, gate, gitleaks, worktree
from linerig import BuilderRig

MARKER = "sk-" + "Q" * 24
SAFE_BARE = {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "safe.bareRepository", "GIT_CONFIG_VALUE_0": "explicit"}
LEAK = f'token = "{MARKER}"\n'
RIG: BuilderRig


def setUpModule():
	global RIG
	RIG = BuilderRig()


def tearDownModule():
	RIG.close()


def fake_gitleaks(folder, code: int, report="", err=()) -> str:
	"""A gitleaks that exits with `code` and prints `err` on stderr; `report` goes to stdout only when it is asked for a JSON report
	on stdout (--report-format json and --report-path -), as real gitleaks does. Works as a .cmd on Windows and a shell script elsewhere."""
	folder.mkdir(exist_ok=True)
	(folder / "report.json").write_text(report, encoding="utf-8", newline="")
	if host.WINDOWS:
		path = folder / "gitleaks.cmd"
		lines = ["@echo off", *[f"echo {x} 1>&2" for x in err],
			'echo %* | findstr /c:"--report-format json" >nul && echo %* | findstr /c:"--report-path -" >nul && type "%~dp0report.json"',
			f"exit /b {code}"]
		path.write_text("\r\n".join(lines) + "\r\n", encoding="utf-8", newline="")
	else:
		path = folder / "gitleaks"
		lines = ["#!/bin/sh", *[f"echo '{x}' >&2" for x in err],
			'case "$*" in *"--report-format json"*) case "$*" in *"--report-path -"*) cat "$(dirname "$0")/report.json";; esac;; esac',
			f"exit {code}"]
		path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
		path.chmod(0o755)
	return str(path)


def passing_gitleaks() -> str:
	"""A gitleaks that finds nothing, for the cases about what the gate does after the scan."""
	return fake_gitleaks(RIG.repo.tmp / "fakebin", 0)


def run_gate(binary: str | None, repo: Path | None = None, rig: BuilderRig | None = None):
	"""(exit code, what it printed, the Die message). `binary` is the pinned gitleaks the gate finds, None when it is not set up.
	`repo` is the checkout to gate, the rig's own by default."""
	rig = rig or RIG
	out = io.StringIO()
	why = ""
	try:
		with mock.patch.object(gitleaks, "find", return_value=binary), contextlib.redirect_stdout(out):
			rc = gate.gate(rig.ctx, rig.forge, repo or rig.root)
	except Die as e:
		rc, why = 1, str(e)
	return rc, out.getvalue(), why


def all_gate_logs(rig: BuilderRig | None = None) -> str:
	return "".join(p.read_text(encoding="utf-8", errors="replace") for p in (rig or RIG).ctx.logs.glob("gate-*.log"))


class LeakMixin:
	"""One planted secret, the gate run once. Subclasses plant it (`plant`) and name the scanner (`gitleaks`; None: not set up)."""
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


class GitleaksMissing(LeakMixin, unittest.TestCase):
	"""Without the pinned gitleaks the gate stops and names the setup command; there is no weaker scan to fall back on (#78)."""
	name = "gitleaks/missing"
	reason = "scanner"

	@classmethod
	def plant(cls):
		RIG.commit("leak.txt", LEAK, "leak")

	def test_it_names_the_setup_command(self):
		self.assertIn(f"scanner error: gitleaks {gitleaks.VERSION} is not set up: run `factory setup-gitleaks`", self.out)
		(line,) = [r for r in RIG.runs() if r["result"] == "fail:scanner"]
		self.assertEqual(("gate", "failed"), (line["station"], line["outcome"]))


class FetchError(LeakMixin, unittest.TestCase):
	name = "gitleaks/fetch-error"
	reason = "verify-source"

	@classmethod
	def plant(cls):
		RIG.commit("leak.txt", LEAK, "leak")
		RIG.git("remote", "set-url", "origin", (RIG.repo.tmp / "missing.git").as_posix())

	@classmethod
	def gitleaks(cls):
		return passing_gitleaks()

	@classmethod
	def tearDownClass(cls):
		RIG.git("remote", "set-url", "origin", RIG.remote.as_posix())

	def test_the_gate_says_it_could_not_read_the_script(self):
		self.assertIn("could not read tools/dev/verify.sh from origin/main: git fetch failed", self.out)

	def test_the_scan_alone_calls_it_a_scanner_error_not_a_secret(self):
		found, lines = gate.scan_secrets(RIG.root, "main", self.gitleaks())
		self.assertEqual((2, "scanner error: could not fetch origin/main"), (found, lines[-1]))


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
		self.assertIn("secret found (value masked): 2 finding(s)", self.out)
		self.assertNotIn("decoy", self.out + all_gate_logs())

	def test_a_file_name_cannot_split_a_printed_line(self):
		self.assertIn("File:        a?Commit:      deadbee.txt\n", all_gate_logs())
		self.assertEqual({"Commit:      abc1234"}, {x for x in self.out.splitlines() if x.startswith("Commit:")})

	def test_a_command_that_runs_the_gate_is_told_the_commits(self):
		with mock.patch.object(gitleaks, "find", return_value=self.gitleaks()), contextlib.redirect_stdout(io.StringIO()):
			done = gate.run_on(RIG.ctx, RIG.forge, RIG.root, "factory/test")
		self.assertEqual(("fail:secret", {"abc1234"}), (done.result, done.commits))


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


class GitleaksEmptyReport(LeakMixin, unittest.TestCase):
	"""Exit 1 says a leak was found; a report naming none is a scanner error, never a pass."""
	name = "gitleaks/empty-report"
	reason = "scanner"

	@classmethod
	def plant(cls):
		RIG.commit("leak.txt", LEAK, "leak")

	@classmethod
	def gitleaks(cls):
		return fake_gitleaks(RIG.repo.tmp / "fakebin", 1, "[]")

	def test_it_is_a_scanner_error(self):
		self.assertIn("scanner error: gitleaks printed no readable report", self.out)


class GitleaksOddFinding(LeakMixin, unittest.TestCase):
	"""A finding without a commit, or one that is not an object, does not hide the readable ones."""
	name = "gitleaks/odd-finding"

	@classmethod
	def plant(cls):
		RIG.commit("leak.txt", LEAK, "leak")

	@classmethod
	def gitleaks(cls):
		good = {"RuleID": "generic", "File": "leak.txt", "Commit": "abc1234", "Match": LEAK.strip()}
		no_commit = {"RuleID": "aws", "File": "b.txt", "Match": LEAK.strip()}
		return fake_gitleaks(RIG.repo.tmp / "fakebin", 1, json.dumps([good, no_commit, "odd"]))

	def test_the_readable_findings_are_logged(self):
		log = all_gate_logs()
		self.assertIn("RuleID:      generic\nFile:        leak.txt\nCommit:      abc1234\n", log)
		self.assertIn("RuleID:      aws\nFile:        b.txt\nCommit:      ?\n", log)
		self.assertIn("1 more finding(s) could not be read", log)
		self.assertIn("secret found (value masked): 2 finding(s)", self.out)


class GitleaksManyFindings(LeakMixin, unittest.TestCase):
	"""With more findings than the printed tail holds, what the gate prints still says a secret was found."""
	name = "gitleaks/many-findings"

	@classmethod
	def plant(cls):
		RIG.commit("leak.txt", LEAK, "leak")

	@classmethod
	def gitleaks(cls):
		found = [{"RuleID": "generic", "File": f"f{i:02d}.txt", "Commit": "abc1234", "Match": LEAK.strip()} for i in range(20)]
		return fake_gitleaks(RIG.repo.tmp / "fakebin", 1, json.dumps(found))

	def test_the_masked_secret_line_is_printed(self):
		self.assertIn("secret found (value masked): 20 finding(s)", self.out)
		self.assertIn("File:        f19.txt", self.out)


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


class GitleaksLogsAnError(LeakMixin, unittest.TestCase):
	"""An error in gitleaks' log is a scanner error whatever its exit code, and none of that log is copied (GHSA-gx6x-c6f5-p47q)."""
	name = "gitleaks/logs an error"
	reason = "scanner"

	@classmethod
	def plant(cls):
		RIG.commit("leak.txt", LEAK, "leak")

	@classmethod
	def gitleaks(cls):
		return fake_gitleaks(RIG.repo.tmp / "fakebin", 0, err=[f"9:33AM ERR boom {MARKER}"])

	def test_it_says_what_to_run_and_what_to_put_right(self):
		self.assertRegex(self.out, r"scanner error: git reported a problem .*: run `git -C .+ log .+`, put right what git's message names")
		self.assertNotIn("boom", self.out + all_gate_logs())


class GitleaksLogsAnErrorAndFinds(GitleaksLogsAnError):
	"""The same when gitleaks also reports a finding: the error wins."""
	name = "gitleaks/logs an error and reports a finding"

	@classmethod
	def gitleaks(cls):
		found = [{"RuleID": "generic-api-key", "File": "leak.txt", "Commit": "0" * 40}]
		return fake_gitleaks(RIG.repo.tmp / "fakebin", 1, json.dumps(found), err=[f"9:33AM ERR boom {MARKER}"])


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


class GitleaksSettingsMissing(LeakMixin, unittest.TestCase):
	"""Without the factory's settings for the pinned version (a version bump that forgot them) the gate stops."""
	name = "gitleaks/settings missing"
	reason = "scanner"

	@classmethod
	def plant(cls):
		RIG.commit("leak.txt", LEAK, "leak")
		patch = mock.patch.object(gate, "GITLEAKS_DEFAULTS", RIG.repo.tmp / f"gitleaks-{gitleaks.VERSION}.toml")
		patch.start()
		cls.addClassCleanup(patch.stop)

	@classmethod
	def gitleaks(cls):
		return fake_gitleaks(RIG.repo.tmp / "fakebin", 0)

	def test_the_log_names_the_settings(self):
		self.assertIn(f"scanner error: the factory's settings for gitleaks {gitleaks.VERSION} are missing", self.out)


class GitleaksDecodeFails(LeakMixin, unittest.TestCase):
	name = "gitleaks/decode fails"
	reason = "scanner"

	@classmethod
	def plant(cls):
		RIG.commit("leak.txt", LEAK, "leak")
		patch = mock.patch.object(gate.decoded, "copy", side_effect=gate.decoded.Failed("git cat-file exited 1"))
		patch.start()
		cls.addClassCleanup(patch.stop)

	@classmethod
	def gitleaks(cls):
		return fake_gitleaks(RIG.repo.tmp / "fakebin", 0)

	def test_it_is_a_scanner_error(self):
		self.assertIn("scanner error: could not decode the branch's files (git cat-file exited 1)", self.out)


class GitleaksDecodedLogOptsRefused(LeakMixin, unittest.TestCase):
	name = "gitleaks/decoded log-opts-refused"
	reason = "scanner"

	@classmethod
	def plant(cls):
		RIG.commit("leak.txt", LEAK.encode("utf-16"), "leak")
		patch = mock.patch.object(gate.decoded, "NEW_COMMITS", ("--no-such-log-option",))
		patch.start()
		cls.addClassCleanup(patch.stop)

	@classmethod
	def gitleaks(cls):
		return fake_gitleaks(RIG.repo.tmp / "fakebin", 0)

	def test_it_is_a_scanner_error(self):
		self.assertIn("scanner error: git does not accept the log options for gitleaks in the decoded copy", self.out)


class DecodedLogOptsWithGitDirSet(unittest.TestCase):
	def test_a_ref_that_only_the_checkout_has_is_refused(self):
		RIG.reset()
		RIG.fresh_branch("factory/test")
		RIG.commit("d.txt", "nothing to see\n".encode("utf-16"), "d")
		config = RIG.root / ".git" / "config"
		self.addCleanup(config.write_bytes, config.read_bytes())
		with mock.patch.object(gate.decoded, "NEW_COMMITS", ("factory/test",)), \
				mock.patch.dict(os.environ, {"GIT_DIR": str(RIG.root / ".git")}):
			rc, lines = gate.scan_secrets(RIG.root, "main", passing_gitleaks())
		self.assertEqual(2, rc)
		self.assertIn("scanner error: git does not accept the log options for gitleaks in the decoded copy", lines[-1])


class CommitTextsUnreadable(LeakMixin, unittest.TestCase):
	"""When the commits' texts can't be prepared for the scan, the gate stops."""
	name = "gitleaks/commit texts unreadable"
	reason = "scanner"

	@classmethod
	def plant(cls):
		RIG.commit("leak.txt", LEAK, "leak")
		patch = mock.patch.object(gate, "commit_texts", return_value=None)
		patch.start()
		cls.addClassCleanup(patch.stop)

	@classmethod
	def gitleaks(cls):
		return fake_gitleaks(RIG.repo.tmp / "fakebin", 0)

	def test_the_log_says_so(self):
		self.assertIn("scanner error: could not read the text of the branch's commits", self.out)


class CommitTextsGitFails(unittest.TestCase):
	"""commit_texts gives no repository when git fails, so CommitTextsUnreadable's stop follows."""
	def setUp(self):
		RIG.reset()
		RIG.fresh_branch("factory/test")
		RIG.commit("a.txt", "a\n", "a")
		self.gitdir = Path(RIG.git("rev-parse", "--absolute-git-dir").strip())
		own = tempfile.TemporaryDirectory()
		self.addCleanup(own.cleanup)
		self.own = Path(own.name)

	def test_commits_git_cannot_list(self):
		self.assertIsNone(gate.commit_texts(self.gitdir, "origin/no-such-branch..HEAD", self.own))

	def test_added_names_git_cannot_list(self):
		real = gate._git_bytes

		def failing(repo, *args, **kwargs):
			r = real(repo, *args, **kwargs)
			return subprocess.CompletedProcess(r.args, 1, r.stdout, r.stderr) if args[0] == "diff-tree" else r
		with mock.patch.object(gate, "_git_bytes", failing):
			self.assertIsNone(gate.commit_texts(self.gitdir, "origin/main..HEAD", self.own))

	def test_a_folder_git_cannot_write_a_repository_in(self):
		not_a_folder = self.own / "file"
		not_a_folder.write_text("")
		self.assertIsNone(gate.commit_texts(self.gitdir, "origin/main..HEAD", not_a_folder))

	def test_the_same_calls_with_good_arguments_give_a_repository(self):
		self.assertEqual(self.own / ".git", gate.commit_texts(self.gitdir, "origin/main..HEAD", self.own))


# Built in pieces so this file holds no key-shaped literal.
REAL_KEY = "AKIA" + "QYLPMN5HHHFPZAM2"
# CI sets this: a missing gitleaks there is a broken install, so the real-gitleaks tests fail instead of skipping (#82).
REQUIRE_GITLEAKS = bool(os.environ.get("FACTORY_REQUIRE_GITLEAKS"))


@functools.cache
def _gitleaks_on_path() -> tuple[str | None, str]:
	"""(the gitleaks on PATH when it is the pinned version, else None with why not)."""
	found = shutil.which("gitleaks")
	if not found:
		return None, "gitleaks is not on PATH"
	version = subprocess.run([found, "version"], capture_output=True, text=True).stdout.strip()
	if version.lstrip("v") != gitleaks.VERSION:
		return None, f"gitleaks on PATH is {version!r}, not the pinned {gitleaks.VERSION}"
	return found, ""


def real_gitleaks() -> str:
	"""The rule for every test that runs real gitleaks: the pinned version on PATH. Without it the test skips, or fails when
	FACTORY_REQUIRE_GITLEAKS is set. Call it from setUpClass."""
	found, why = _gitleaks_on_path()
	if found:
		return found
	if REQUIRE_GITLEAKS:
		raise AssertionError(f"FACTORY_REQUIRE_GITLEAKS is set but {why}")
	raise unittest.SkipTest(why)


class RealGitleaksMerge(LeakMixin, unittest.TestCase):
	"""Real gitleaks must see a secret only a merge commit adds, also when a later commit removes it (#45)."""
	name = "gitleaks/merge-removed"
	marker = REAL_KEY
	encoding = "utf-8"

	@classmethod
	def gitleaks(cls):
		return real_gitleaks()

	@classmethod
	def plant(cls):
		RIG.git("checkout", "-q", "-f", "-B", "side3", "main")
		RIG.commit("side3.txt", "side3\n", "side3")
		RIG.git("checkout", "-q", "factory/test")
		RIG.git("merge", "-q", "--no-ff", "--no-commit", "side3")
		RIG.commit("evil3.txt", f'aws_key = "{REAL_KEY}"\n'.encode(cls.encoding), "merge3")
		RIG.git("rm", "-q", "evil3.txt")
		RIG.git("commit", "-q", "-m", "remove")


class RealGitleaksOwn(LeakMixin):
	"""The gitleaks scan runs with the factory's own settings, not the branch's (GHSA-6mwg-55mf-873w)."""
	marker = REAL_KEY

	gitleaks = RealGitleaksMerge.gitleaks


class RealGitleaksInlineAllow(RealGitleaksOwn, unittest.TestCase):
	name = "gitleaks/inline allow"

	@classmethod
	def plant(cls):
		RIG.commit("b.txt", f'aws_key = "{REAL_KEY}" # gitleaks:allow\n', "b")


class RealGitleaksBranchConfig(RealGitleaksOwn, unittest.TestCase):
	name = "gitleaks/branch config"

	@classmethod
	def plant(cls):
		RIG.commit(".gitleaks.toml", "[allowlist]\npaths = ['c.txt']\n", "config")
		RIG.commit("c.txt", f'aws_key = "{REAL_KEY}"\n', "c")


class RealGitleaksBranchIgnoreFile(RealGitleaksOwn, unittest.TestCase):
	name = "gitleaks/branch ignore file"

	@classmethod
	def plant(cls):
		sha = RIG.commit("d.txt", f'aws_key = "{REAL_KEY}"\n', "d")
		RIG.commit(".gitleaksignore", f"{sha}:d.txt:aws-access-token:1\n", "ignore")


class RealGitleaksUntrackedIgnoreFile(RealGitleaksOwn, unittest.TestCase):
	name = "gitleaks/untracked ignore file"

	@classmethod
	def plant(cls):
		sha = RIG.commit("d.txt", f'aws_key = "{REAL_KEY}"\n', "d")
		ignore = RIG.root / ".gitleaksignore"
		cls.addClassCleanup(ignore.unlink)  # untracked: the next case's `git add -A` would commit it
		ignore.write_text(f"{sha}:d.txt:aws-access-token:1\n", encoding="utf-8")


class RealGitleaksBranchAttributes(RealGitleaksOwn, unittest.TestCase):
	name = "gitleaks/branch attributes"

	@classmethod
	def plant(cls):
		RIG.commit(".gitattributes", "d.txt -diff\n", "attributes")
		RIG.commit("d.txt", f'aws_key = "{REAL_KEY}"\n', "d")


class RealGitleaksEveryPath(RealGitleaksOwn, unittest.TestCase):
	"""Every file is scanned whatever its name, and the log names each one with its own commit."""
	name = "gitleaks/every path"
	paths = ("go.sum", "package-lock.json", "yarn.lock", "node_modules/x.txt", "x.png", "x.pdf", "gradle/verification-metadata.xml")

	@classmethod
	def plant(cls):
		generic = "api_token = " + "Zx9qT4mKp7LwB2vN8rJd5hYc3G"
		cls.commits = {p: RIG.commit(p, f'first line\naws_key = "{REAL_KEY}"\n{generic}\n', p) for p in cls.paths}

	def test_the_log_names_each_file_and_commit(self):
		log = all_gate_logs()
		for path, commit in self.commits.items():
			with self.subTest(path):
				self.assertIn(f"RuleID:      aws-access-token\nFile:        {path}\nCommit:      {commit}\n", log)
				self.assertIn(f"RuleID:      generic-api-key\nFile:        {path}\nCommit:      {commit}\n", log)


class RealGitleaksKeyOnAnExemptLine(RealGitleaksOwn, unittest.TestCase):
	"""A key on the line of a public value that the scan lets through is still found."""
	name = "gitleaks/key on an exempt line"

	@classmethod
	def plant(cls):
		token = "Zx9qT4mKp7" + "LwB2vN8rJd5hYc3G"
		checksum = f"api_token={token} v1.0.0 h1:" + "JUlcxA8oAtauLfiH8FX2/FkAWHAdi0QtGCGc+hofE98=\n"
		files = {
			"gradle/verification-metadata.xml": '<trusted-key id="' + "0057FBD7F284A1C1B4F1E891EE6E41E5483F557D"
				+ f'" group="org.example" api_token="{token}"/>\n',
			"gradle.lockfile": 'org.slf4j:slf4j-api:2.0.17=' + f'spotbugsSlf4j api_token="{token}"\n',
			"go.sum": checksum,
			"go.work.sum": checksum,
		}
		cls.commits = {path: RIG.commit(path, text, path) for path, text in files.items()}

	def test_the_log_names_each_file_and_commit(self):
		log = all_gate_logs()
		for path, commit in self.commits.items():
			with self.subTest(path):
				self.assertIn(f"RuleID:      generic-api-key\nFile:        {path}\nCommit:      {commit}\n", log)


class RealGitleaksTokenBesideExamples(RealGitleaksOwn, unittest.TestCase):
	"""A file whose published example tokens the scan lets through is still scanned for any other token."""
	name = "gitleaks/token beside examples"
	marker = "Zx9qT4mKp7LwB2vN8rJd" + "5hYc3GsF6aQe1UiX"
	path = "@octokit/auth-token/README.md"

	@classmethod
	def plant(cls):
		cls.commits = {rule: RIG.commit(cls.path, f"{prefix}{cls.marker}\n", rule)
			for rule, prefix in (("github-pat", "ghp_"), ("github-app-token", "ghs_"))}

	def test_the_log_names_each_rule_and_commit(self):
		log = all_gate_logs()
		for rule, commit in self.commits.items():
			with self.subTest(rule):
				self.assertIn(f"RuleID:      {rule}\nFile:        {self.path}\nCommit:      {commit}\n", log)


class RealGitleaksNoPrefix(RealGitleaksOwn, unittest.TestCase):
	name = "gitleaks/diff.noprefix"

	@classmethod
	def plant(cls):
		RIG.git("config", "diff.noprefix", "true")
		cls.addClassCleanup(RIG.git, "config", "--unset", "diff.noprefix")
		RIG.commit("sub/d.txt", f'aws_key = "{REAL_KEY}"\n', "d")

	def test_the_run_names_the_whole_path(self):
		self.assertRegex(self.out, r"(?m)^File:\s+sub/d\.txt$")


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


class RealGitleaksBinaryFile(RealGitleaksOwn, unittest.TestCase):
	name = "gitleaks/binary file"

	@classmethod
	def plant(cls):
		RIG.commit("d.dat", f'aws_key = "{REAL_KEY}"\n\0\n', "d")


class RealGitleaksUtf16(RealGitleaksOwn, unittest.TestCase):
	name = "gitleaks/utf-16"
	encoding = "utf-16"

	@classmethod
	def content(cls) -> bytes:
		return f'first line\naws_key = "{REAL_KEY}"\n'.encode(cls.encoding)

	@classmethod
	def plant(cls):
		cls.sha = RIG.commit("sub/d.txt", cls.content(), "d")
		RIG.commit("sub/d.txt", "first line\n".encode(cls.encoding), "remove")

	def test_the_log_names_the_file_and_commit(self):
		self.assertIn(f"RuleID:      aws-access-token\nFile:        sub/d.txt\nCommit:      {self.sha}\n", self.out)


class RealGitleaksUtf16BigEndian(RealGitleaksUtf16):
	name = "gitleaks/utf-16-be"
	encoding = "utf-16-be"


class RealGitleaksUtf32(RealGitleaksUtf16):
	name = "gitleaks/utf-32"
	encoding = "utf-32"


class RealGitleaksUtf16Appended(RealGitleaksUtf16):
	"""Windows PowerShell 5's `>>` adds UTF-16 lines to a UTF-8 file."""
	name = "gitleaks/utf-16 appended"
	encoding = "utf-16-le"

	@classmethod
	def content(cls) -> bytes:
		return b"odd\r\n" + super().content()


class RealGitleaksUtf16AddedLine(RealGitleaksUtf16):
	name = "gitleaks/utf-16 added line"

	@classmethod
	def plant(cls):
		RIG.commit("sub/d.txt", "first line\n".encode(cls.encoding), "no key")
		super().plant()


class RealGitleaksUtf16SafeBareRepository(RealGitleaksUtf16):
	name = "gitleaks/utf-16 safe.bareRepository"

	@classmethod
	def plant(cls):
		patch = mock.patch.dict(os.environ, SAFE_BARE)
		patch.start()
		cls.addClassCleanup(patch.stop)
		super().plant()


class RealGitleaksUtf16Merge(RealGitleaksMerge):
	name = "gitleaks/utf-16 merge-removed"
	encoding = "utf-16"


class RealGitleaksRootCommit(RealGitleaksOwn, unittest.TestCase):
	name = "gitleaks/root commit"
	encoding = "utf-8"

	@classmethod
	def plant(cls):
		RIG.git("config", "log.showRoot", "false")
		cls.addClassCleanup(RIG.git, "config", "--unset", "log.showRoot")
		RIG.git("checkout", "-q", "--orphan", "other-root")
		RIG.commit("d.txt", f'aws_key = "{REAL_KEY}"\n'.encode(cls.encoding), "d")
		RIG.git("checkout", "-q", "-f", "factory/test")
		RIG.git("merge", "-q", "--allow-unrelated-histories", "-s", "ours", "-m", "merge", "other-root")
		RIG.git("branch", "-q", "-D", "other-root")


class RealGitleaksUtf16RootCommit(RealGitleaksRootCommit):
	name = "gitleaks/utf-16 root commit"
	encoding = "utf-16"


class RealGitleaksUnfinishedScan(RealGitleaksOwn):
	"""When git prints a message during the scan that gitleaks does not know as harmless, the result is a scanner error, with a
	key on the branch or without one (GHSA-gx6x-c6f5-p47q). Subclasses set git up for it (`prepare`, or `env` for the scan alone)."""
	reason = "scanner"
	env: dict[str, str] = {}

	@classmethod
	def prepare(cls) -> Path:
		"""Returns the checkout to commit in and gate, on the branch factory/test."""
		raise NotImplementedError

	@classmethod
	def run_with(cls, text: str):
		(cls.root / "d.txt").write_text(text, encoding="utf-8")
		RIG.repo.git("add", "d.txt", cwd=cls.root)
		RIG.repo.git("commit", "-q", "-m", "d", cwd=cls.root)
		with mock.patch.dict(os.environ, cls.env):
			return run_gate(cls.gitleaks(), cls.root)

	@classmethod
	def setUpClass(cls):
		cls.gitleaks()  # skips here, before anything is set up
		RIG.reset()
		RIG.fresh_branch("factory/test", pushed=True)
		cls.root = cls.prepare()
		cls.start = worktree.head(cls.root)
		cls.rc, cls.out, cls.why = cls.run_with(f'aws_key = "{REAL_KEY}"\n')

	def test_the_command_it_names_shows_git_s_message(self):
		(command,) = re.findall(r"run `(git .+?)`", self.out)
		r = subprocess.run(shlex.split(command), cwd=RIG.repo.tmp, env={**os.environ, **self.env}, capture_output=True, text=True)
		self.assertEqual("", r.stdout)
		self.assertNotEqual("", r.stderr)

	def test_a_branch_without_a_key_is_a_scanner_error_too(self):
		RIG.repo.git("reset", "-q", "--hard", self.start, cwd=self.root)
		_, out, why = self.run_with("nothing to see\n")
		self.assertIn("GATE=fail:scanner (not pushed)", out, why)


class RealGitleaksRepositorySetting(RealGitleaksUnfinishedScan, unittest.TestCase):
	name = "gitleaks/repository setting"

	@classmethod
	def prepare(cls):
		attributes = RIG.root / ".git/info/attributes"
		attributes.parent.mkdir(exist_ok=True)
		attributes.write_text("!d.txt diff\n", encoding="utf-8")
		cls.addClassCleanup(attributes.unlink)
		return RIG.root


class RealGitleaksMachineSetting(RealGitleaksUnfinishedScan, unittest.TestCase):
	name = "gitleaks/machine setting"

	@classmethod
	def prepare(cls):
		config = RIG.repo.tmp / "machine.gitconfig"
		config.write_text(f"[diff]\n\torderFile = {(RIG.repo.tmp / 'missing-order').as_posix()}\n", encoding="utf-8")
		cls.env = {"GIT_CONFIG_GLOBAL": str(config)}
		return RIG.root


class RealGitleaksMachineSettingCommitText(RealGitleaksMachineSetting):
	"""The same when only the scan of the commits' own text meets it: the branch changes no file."""
	name = "gitleaks/machine setting, commit text"
	# That scan reads a repository of the gate's own, which is gone once the gate returns, so the command it names is not run here.
	test_the_command_it_names_shows_git_s_message = None

	@classmethod
	def run_with(cls, text: str):
		RIG.repo.git("commit", "-q", "--allow-empty", "-m", f"d\n\n{text}", cwd=cls.root)
		with mock.patch.dict(os.environ, cls.env):
			return run_gate(cls.gitleaks(), cls.root)


class RealGitleaksBareClone(RealGitleaksUnfinishedScan, unittest.TestCase):
	name = "gitleaks/worktree of a bare clone"

	@classmethod
	def prepare(cls):
		bare, root = RIG.repo.tmp / "clone.git", RIG.repo.tmp / "clone-worktree"
		RIG.git("clone", "-q", "--bare", RIG.remote.as_posix(), str(bare))
		RIG.repo.git("config", "remote.origin.fetch", "+refs/heads/*:refs/remotes/origin/*", cwd=bare)
		RIG.repo.git("worktree", "add", "-q", "-b", "factory/test", str(root), "main", cwd=bare)
		(root / ".mailmap").mkdir()
		(root / ".mailmap/x").write_text("x\n", encoding="utf-8")
		RIG.repo.git("add", ".mailmap", cwd=root)
		RIG.repo.git("commit", "-q", "-m", "folder", cwd=root)
		return root


class RealGitleaksSkippedRenameDetection(RealGitleaksOwn, unittest.TestCase):
	"""Git's warning that it skipped rename detection leaves the scan whole: a key is still reported as found."""
	name = "gitleaks/skipped rename detection"

	@classmethod
	def plant(cls):
		for key, value in (("diff.renames", "copies"), ("diff.renameLimit", "1")):
			RIG.git("config", key, value)
			cls.addClassCleanup(RIG.git, "config", "--unset", key)
		for i in range(3):
			RIG.write(f"old/{i}.txt", f"file {i}\n" * 50)
		RIG.commit("d.txt", f'aws_key = "{REAL_KEY}"\n', "d")
		for i in range(3):
			RIG.git("rm", "-q", f"old/{i}.txt")
			RIG.write(f"new/{i}.txt", f"file {i}\n" * 50 + "moved\n")
		RIG.commit("e.txt", "e\n", "move")

	def test_git_does_warn(self):
		r = host.git(RIG.root, "log", "-p", "--output=/dev/null", "origin/main..HEAD")
		self.assertIn("rename detection was skipped", r.stderr)


class RealGitleaksStoredNewestCommit(RealGitleaksOwn, unittest.TestCase):
	"""The gate reads the commits as they are stored, as the push sends them (GHSA-6mwg-55mf-873w)."""
	name = "gitleaks/stored newest commit"

	@classmethod
	def plant(cls):
		sha = RIG.commit("d.txt", f'aws_key = "{REAL_KEY}"\n', "d")
		RIG.git("replace", sha, RIG.git("commit-tree", "main^{tree}", "-p", "main", "-m", "d").strip())
		cls.addClassCleanup(RIG.git, "replace", "-d", sha)


class RealGitleaksStoredOlderCommit(RealGitleaksOwn, unittest.TestCase):
	name = "gitleaks/stored older commit"

	@classmethod
	def plant(cls):
		RealGitleaksStoredNewestCommit.plant.__func__(cls)
		RIG.git("--no-replace-objects", "rm", "-q", "d.txt")
		RIG.git("--no-replace-objects", "commit", "-q", "-m", "remove")


def plant_parents(case, sha: str, *parents: str) -> None:
	grafts = RIG.root / ".git/info/grafts"
	grafts.parent.mkdir(exist_ok=True)
	grafts.write_text(" ".join((sha, *parents)) + "\n", encoding="utf-8", newline="\n")
	case.addClassCleanup(grafts.unlink)


class RealGitleaksStoredParents(RealGitleaksOwn, unittest.TestCase):
	name = "gitleaks/stored parents"

	@classmethod
	def plant(cls):
		sha = RIG.commit("d.txt", f'aws_key = "{REAL_KEY}"\n', "d")
		plant_parents(cls, sha, sha)


class RealGitleaksStoredParentsWithCommitGraph(RealGitleaksOwn, unittest.TestCase):
	"""A commit's parents are read from the commit itself, whatever git's commit-graph file says (GHSA-3prw-mgmj-c3h5)."""
	name = "gitleaks/stored parents, commit-graph"

	@classmethod
	def plant(cls):
		sha = RIG.commit("d.txt", f'aws_key = "{REAL_KEY}"\n', "d")
		RIG.commit("e.txt", "e\n", "e")
		RIG.git("commit-graph", "write", "--reachable")
		graph = RIG.root / ".git/objects/info/commit-graph"
		graph.chmod(0o644)
		cls.addClassCleanup(graph.unlink)
		data = bytearray(graph.read_bytes())
		# gitformat-commit-graph: an 8-byte header, then a table of (4-byte chunk id, 8-byte offset).
		chunks = {bytes(data[at:at + 4]): int.from_bytes(data[at + 4:at + 12], "big") for at in range(8, 8 + 12 * data[6], 12)}
		count = int.from_bytes(data[chunks[b"OIDF"] + 255 * 4:][:4], "big")
		ids = [data[chunks[b"OIDL"] + 20 * i:][:20].hex() for i in range(count)]
		first_parent = chunks[b"CDAT"] + 36 * ids.index(sha) + 20
		data[first_parent:first_parent + 4] = ids.index(sha).to_bytes(4, "big")
		graph.write_bytes(data)


class RealGitleaksFetchedBase(RealGitleaksOwn, unittest.TestCase):
	"""The scan starts from the base branch as the gate's own fetch returned it (GHSA-3prw-mgmj-c3h5)."""
	name = "gitleaks/fetched base"

	@classmethod
	def plant(cls):
		RIG.commit("d.txt", f'aws_key = "{REAL_KEY}"\n', "d")
		main = RIG.git("rev-parse", "origin/main").strip()
		RIG.git("config", "remote.origin.fetch", "+refs/heads/*:refs/remotes/elsewhere/*")
		cls.addClassCleanup(RIG.git, "config", "remote.origin.fetch", "+refs/heads/*:refs/remotes/origin/*")
		RIG.git("update-ref", "refs/remotes/origin/main", "HEAD")
		cls.addClassCleanup(RIG.git, "update-ref", "refs/remotes/origin/main", main)


class PushSendsStoredParents(unittest.TestCase):
	def test_the_push_sends_only_the_commits_the_scan_read(self):
		RIG.reset()
		RIG.fresh_branch("other")
		other = RIG.commit("other.txt", "other\n", "other")
		RIG.fresh_branch("factory/test", pushed=True)
		sha = RIG.commit("clean.txt", "nothing to see\n", "clean")
		plant_parents(type(self), sha, RIG.git("rev-parse", "main").strip(), other)
		rc, out, why = run_gate(passing_gitleaks())
		self.assertEqual((0, ""), (rc, why), out)
		self.assertTrue(RIG.remote_has("factory/test"))
		sent = RIG.git("--git-dir", RIG.remote.as_posix(), "cat-file", "--batch-all-objects", "--batch-check=%(objectname)").split()
		self.assertFalse(other in sent, "the push sent a commit the scan did not read")


class CommitTextCase(RealGitleaksOwn):
	"""The text of every commit the branch adds is scanned like its files (GHSA-6mwg-55mf-873w)."""
	MESSAGE = f'work\n\naws_key = "{REAL_KEY}"\n'

	def test_the_log_names_the_commit_and_says_it_is_no_file(self):
		self.assertIn(f"RuleID:      aws-access-token\nFile:        {gate.COMMIT_TEXT}\nCommit:      {self.sha}\n", self.out)
		self.assertIn("secret found (value masked): 1 finding(s)", self.out)


class RealGitleaksNewestCommitText(CommitTextCase, unittest.TestCase):
	name = "gitleaks/newest commit's text"

	@classmethod
	def plant(cls):
		RIG.commit("a.txt", "a\n", "a")
		cls.sha = RIG.commit("b.txt", "b\n", cls.MESSAGE.rstrip("\n") + " # gitleaks:allow\n")


class RealGitleaksOlderCommitText(CommitTextCase, unittest.TestCase):
	name = "gitleaks/older commit's text"

	@classmethod
	def plant(cls):
		cls.sha = RIG.commit("a.txt", "a\n", cls.MESSAGE)
		RIG.commit("b.txt", "b\n", "b")
		RIG.commit("c.txt", "c\n", "c")


class RealGitleaksMergeCommitText(CommitTextCase, unittest.TestCase):
	name = "gitleaks/merge commit's text"

	@classmethod
	def plant(cls):
		RIG.git("checkout", "-q", "-f", "-B", "side4", "main")
		RIG.commit("side4.txt", "side4\n", "side4")
		RIG.git("checkout", "-q", "factory/test")
		RIG.git("merge", "-q", "--no-ff", "-m", cls.MESSAGE, "side4")
		cls.sha = worktree.head(RIG.root)
		RIG.commit("b.txt", "b\n", "b")


class RealGitleaksMergedInCommitText(CommitTextCase, unittest.TestCase):
	name = "gitleaks/merged-in commit's text"

	@classmethod
	def plant(cls):
		RIG.git("checkout", "-q", "-f", "-B", "side5", "main")
		cls.sha = RIG.commit("side5.txt", "side5\n", cls.MESSAGE)
		RIG.git("checkout", "-q", "factory/test")
		RIG.commit("a.txt", "a\n", "a")
		RIG.git("merge", "-q", "--no-ff", "-m", "merge", "side5")


class RealGitleaksStoredCommitText(CommitTextCase, unittest.TestCase):
	name = "gitleaks/stored commit's text"

	@classmethod
	def plant(cls):
		cls.sha = RIG.commit("a.txt", "a\n", cls.MESSAGE)
		RIG.git("replace", cls.sha, RIG.git("commit-tree", cls.sha + "^{tree}", "-p", "main", "-m", "work").strip())
		cls.addClassCleanup(RIG.git, "replace", "-d", cls.sha)


class RealGitleaksCommitTextLogEncoding(CommitTextCase, unittest.TestCase):
	name = "gitleaks/commit text, log encoding"

	@classmethod
	def plant(cls):
		# In the environment, so that it holds in every repository, as a machine's own git config does.
		patch = mock.patch.dict(os.environ, {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "i18n.logOutputEncoding", "GIT_CONFIG_VALUE_0": "UTF-16"})
		patch.start()
		cls.addClassCleanup(patch.stop)
		cls.sha = RIG.commit("a.txt", "a\n", cls.MESSAGE)


class NameCase(RealGitleaksOwn):
	"""The names of the files and folders that every commit of the branch adds are scanned, and the log prints none that has a
	finding (GHSA-3prw-mgmj-c3h5)."""
	label = gate.NAME_TEXT
	rules = ("aws-access-token",)

	def test_the_log_names_the_commit_and_says_it_is_a_name(self):
		for rule in self.rules:
			self.assertIn(f"RuleID:      {rule}\nFile:        {self.label}\nCommit:      {self.sha}\n", self.out)
		self.assertIn(f"secret found (value masked): {len(self.rules)} finding(s)", self.out)


class RealGitleaksFileName(NameCase, unittest.TestCase):
	name = "gitleaks/file name"
	rules = ("aws-access-token", "generic-api-key")

	@classmethod
	def plant(cls):
		cls.sha = RIG.commit(f"aws_key={REAL_KEY}.txt", "x\n", "a")


class RealGitleaksFolderName(NameCase, unittest.TestCase):
	name = "gitleaks/folder name"

	@classmethod
	def plant(cls):
		cls.sha = RIG.commit(f"docs/aws_key = {REAL_KEY}/x.txt", "x\n", "a")


class RealGitleaksNonAsciiName(NameCase, unittest.TestCase):
	"""Names are read as git stores them, not as it quotes them."""
	name = "gitleaks/non-ASCII name"

	@classmethod
	def plant(cls):
		cls.sha = RIG.commit(f"é{REAL_KEY}é.txt", "x\n", "a")


class RealGitleaksNameBeforeExtension(NameCase, unittest.TestCase):
	"""A key whose rule wants a space or the end of the line after it."""
	name = "gitleaks/name before an extension"
	marker = "sk_" + "live_" + "Zx9qT4mKp7LwB2vN8rJd5hYc"
	rules = ("stripe-access-token",)

	@classmethod
	def plant(cls):
		cls.sha = RIG.commit(f"{cls.marker}.txt", "x\n", "a")


class RealGitleaksRenamedToName(NameCase, unittest.TestCase):
	name = "gitleaks/renamed to the name"

	@classmethod
	def plant(cls):
		RIG.commit("a.txt", "a\n" * 20, "a")
		RIG.git("mv", "a.txt", f"{REAL_KEY}.txt")
		RIG.git("commit", "-q", "-m", "rename")
		cls.sha = worktree.head(RIG.root)


class RealGitleaksRemovedName(NameCase, unittest.TestCase):
	"""An older commit's name, which a later commit removes."""
	name = "gitleaks/removed name"

	@classmethod
	def plant(cls):
		cls.sha = RIG.commit(f"{REAL_KEY}.txt", "x\n", "a")
		RIG.git("rm", "-q", f"{REAL_KEY}.txt")
		RIG.git("commit", "-q", "-m", "remove")


class RealGitleaksCleanedName(NameCase, unittest.TestCase):
	"""An older commit's name, which a later commit changes to a clean one."""
	name = "gitleaks/cleaned name"

	@classmethod
	def plant(cls):
		cls.sha = RIG.commit(f"{REAL_KEY}.txt", "x\n", "a")
		RIG.git("mv", f"{REAL_KEY}.txt", "clean.txt")
		RIG.git("commit", "-q", "-m", "rename")


class RealGitleaksMergeName(NameCase, unittest.TestCase):
	"""A name only the merge commit itself adds."""
	name = "gitleaks/merge commit's name"

	@classmethod
	def plant(cls):
		RIG.git("checkout", "-q", "-f", "-B", "side6", "main")
		RIG.commit("side6.txt", "side6\n", "side6")
		RIG.git("checkout", "-q", "factory/test")
		RIG.git("merge", "-q", "--no-ff", "--no-commit", "side6")
		cls.sha = RIG.commit(f"{REAL_KEY}.txt", "x\n", "merge")


class RealGitleaksMergedInName(NameCase, unittest.TestCase):
	"""A name in a commit that only a merge brings in; the merge itself is not a second finding."""
	name = "gitleaks/merged-in commit's name"

	@classmethod
	def plant(cls):
		RIG.git("checkout", "-q", "-f", "-B", "side7", "main")
		cls.sha = RIG.commit(f"{REAL_KEY}.txt", "x\n", "side7")
		RIG.git("checkout", "-q", "factory/test")
		RIG.commit("a.txt", "a\n", "a")
		RIG.git("merge", "-q", "--no-ff", "-m", "merge", "side7")


class RealGitleaksRootCommitName(NameCase, unittest.TestCase):
	"""A name in the first commit of an unrelated history that the branch merges."""
	name = "gitleaks/root commit's name"

	@classmethod
	def plant(cls):
		RIG.git("checkout", "-q", "--orphan", "other-root2")
		cls.sha = RIG.commit(f"{REAL_KEY}.txt", "x\n", "root")
		RIG.git("checkout", "-q", "-f", "factory/test")
		RIG.git("merge", "-q", "--allow-unrelated-histories", "-s", "ours", "-m", "merge", "other-root2")
		RIG.git("branch", "-q", "-D", "other-root2")


class RealGitleaksSubmoduleName(NameCase, unittest.TestCase):
	"""A submodule's name counts too, also when the branch's .gitmodules says to leave it out of a diff."""
	name = "gitleaks/submodule name"

	@classmethod
	def plant(cls):
		RIG.git("config", "core.worktree", RIG.root.as_posix())  # git then reads .gitmodules from the git directory too
		cls.addClassCleanup(RIG.git, "config", "--unset", "core.worktree")
		RIG.write(".gitmodules", f'[submodule "s"]\n\tpath = "{REAL_KEY[:8]}""{REAL_KEY[8:]}"\n\turl = ../s\n\tignore = all\n')
		RIG.git("add", ".gitmodules")
		RIG.git("update-index", "--add", "--cacheinfo", f"160000,{worktree.head(RIG.root)},{REAL_KEY}")
		RIG.git("commit", "-q", "-m", "submodule")
		cls.sha = worktree.head(RIG.root)


class RealGitleaksNameAndContent(NameCase, unittest.TestCase):
	"""A finding in the content of a file whose name has one too."""
	name = "gitleaks/name and content"
	label = gate.HIDDEN_NAME
	encoding = "utf-8"

	@classmethod
	def plant(cls):
		RIG.commit("a.txt", "a\n", "a")
		cls.sha = RIG.commit(f"é{REAL_KEY}é/x.txt", f'aws_key = "{REAL_KEY}"\n'.encode(cls.encoding), "b")


class RealGitleaksNameAndUtf16Content(RealGitleaksNameAndContent):
	name = "gitleaks/name and UTF-16 content"
	encoding = "utf-16"


class RealGitleaksWholeNameAndContent(NameCase, unittest.TestCase):
	"""A finding in the content of a file in a folder whose name has one only when it is read whole."""
	name = "gitleaks/whole name and content"
	label = gate.HIDDEN_NAME
	marker = "Zx9qT4mKp7LwB2vN8rJd5hYc3G"

	@classmethod
	def plant(cls):
		RIG.commit("a.txt", "a\n", "a")
		cls.sha = RIG.commit(f"api_token = {cls.marker}/x.txt", f'aws_key = "{REAL_KEY}"\n', "b")


class RealGitleaksNameBesideOtherContent(RealGitleaksOwn, unittest.TestCase):
	"""Only the file with such a name loses its name in the log."""
	name = "gitleaks/name beside other content"

	@classmethod
	def plant(cls):
		cls.shas = {path: RIG.commit(path, f'aws_key = "{REAL_KEY}"\n', "a") for path in ("d.txt", f"{REAL_KEY}.txt")}

	def test_the_log_names_the_other_file(self):
		for path, sha in self.shas.items():
			file = path if path == "d.txt" else gate.HIDDEN_NAME
			self.assertIn(f"RuleID:      aws-access-token\nFile:        {file}\nCommit:      {sha}\n", self.out)


class RealGitleaksNulInCommitText(RealGitleaksOwn, unittest.TestCase):
	"""A commit text with a NUL byte is refused, and the log names the commit."""
	name = "gitleaks/NUL in commit text"
	reason = "scanner"

	@classmethod
	def plant(cls):
		RIG.commit("a.txt", "a\n", "a")
		text = subprocess.run(["git", "-C", str(RIG.root), "cat-file", "commit", "HEAD"], capture_output=True, check=True).stdout
		made = subprocess.run(["git", "-C", str(RIG.root), "hash-object", "-t", "commit", "-w", "--literally", "--stdin"],
			input=text + f'aws_key = "{REAL_KEY}"\n'.encode("utf-16"), capture_output=True, check=True)
		cls.sha = made.stdout.decode().strip()
		RIG.git("reset", "-q", "--hard", cls.sha)

	def test_the_log_names_the_commit(self):
		self.assertIn(f"scanner error: the text of commit {self.sha} holds a NUL byte", self.out)


class NameLines(unittest.TestCase):
	def test_every_part_of_a_path_has_a_line_of_its_own(self):
		lines = gate._name_lines(["d é/api_key=k-1.old.txt".encode()]).decode().split("\n/\n")
		self.assertEqual({"d é/api_key=k-1.old.txt", "d é", "api_key=k-1.old.txt", "d", "api_key=k-1", "old", "txt", ""}, set(lines))


def _entropy(text: str) -> float:
	return -sum(n / len(text) * math.log2(n / len(text)) for n in Counter(text).values())


class RealGitleaksLargeInput(unittest.TestCase):
	@classmethod
	def setUpClass(cls):
		cls.binary = real_gitleaks()
		rng = random.Random(116)
		cls.keys = set()
		while len(cls.keys) < 50_000:
			key = "AKIA" + "".join(rng.choices("ABCDEFGHIJKLMNOPQRSTUVWXYZ234567", k=16))
			if _entropy(key) >= 3.3:
				cls.keys.add(key)
		cls.text = "".join(f"k = {key}\n" for key in sorted(cls.keys))

	def setUp(self):
		RIG.reset()
		RIG.fresh_branch("factory/test")
		self.gitdir = Path(RIG.git("rev-parse", "--absolute-git-dir").strip())

	def assert_every_key_found(self, source: Path, commits: str):
		r = gate.run_gitleaks(self.binary, source, [*gate.GITLEAKS_LOG_OPTS, commits])
		self.assertEqual(1, r.returncode)
		self.assertEqual(len(self.keys), len({f["StartLine"] for f in json.loads(r.stdout) if f["RuleID"] == "aws-access-token"}))

	def test_a_key_on_any_line_of_a_large_hunk_is_found(self):
		RIG.commit("go.sum", self.text, "sums")
		self.assert_every_key_found(self.gitdir, "origin/main..HEAD")

	def test_a_key_on_any_line_of_a_large_commit_text_is_found(self):
		message = RIG.repo.tmp / "message.txt"
		message.write_text(self.text, encoding="utf-8", newline="\n")
		RIG.git("commit", "-q", "--allow-empty", "-F", str(message))
		with tempfile.TemporaryDirectory() as own:
			self.assert_every_key_found(gate.commit_texts(self.gitdir, "origin/main..HEAD", Path(own)), gate.COMMIT_TEXTS)

	def test_a_key_on_any_line_of_a_large_utf_16_file_is_found(self):
		RIG.commit("go.sum", self.text, "sums")
		fewer = self.text.splitlines(keepends=True)[:10_000]
		RIG.commit("go.sum", "".join(fewer).encode("utf-16"), "utf-16")
		with tempfile.TemporaryDirectory() as own:
			copy = gate.decoded.copy(self.gitdir, "HEAD~1..HEAD", Path(own))
			r = gate.run_gitleaks(self.binary, copy, [*gate.GITLEAKS_LOG_OPTS, *gate.decoded.NEW_COMMITS])
		self.assertEqual(1, r.returncode)
		lines = Counter(f["Commit"] for f in json.loads(r.stdout) if f["RuleID"] == "aws-access-token")
		self.assertEqual(len(fewer), max(lines.values()))


class RealGitleaksLinkedWorktree(unittest.TestCase):
	def test_a_bot_run_s_linked_worktree_is_scanned(self):
		binary = real_gitleaks()
		RIG.reset()
		RIG.fresh_branch("factory/test")
		sha = RIG.commit("d.txt", f'aws_key = "{REAL_KEY}"\n', "d")
		RIG.commit(".gitleaksignore", f"{sha}:d.txt:aws-access-token:1\n", "ignore")
		linked = RIG.repo.tmp / "linked"
		RIG.git("worktree", "add", "-q", "--detach", str(linked), "factory/test")
		self.addCleanup(RIG.git, "worktree", "remove", "--force", str(linked))
		self.assertEqual(1, gate.scan_secrets(linked, "main", binary)[0])


class RealGitleaksSeparateGitDir(unittest.TestCase):
	def test_the_scan_of_the_branch_keeps_git_dir(self):
		"""With safe.bareRepository=explicit git reads a git directory of another name only when GIT_DIR names it."""
		binary = real_gitleaks()
		RIG.reset()
		with tempfile.TemporaryDirectory() as tmp:
			checkout, gitdir = Path(tmp) / "checkout", Path(tmp) / "store"
			RIG.git("clone", "-q", f"--separate-git-dir={gitdir}", RIG.git("remote", "get-url", "origin").strip(), str(checkout))
			(checkout / "d.txt").write_text(f'aws_key = "{REAL_KEY}"\n', encoding="utf-8")
			RIG.repo.git("add", "d.txt", cwd=checkout)
			RIG.repo.git("-c", "user.name=t", "-c", "user.email=t@example.test", "commit", "-q", "-m", "d", cwd=checkout)
			with mock.patch.dict(os.environ, {**SAFE_BARE, "GIT_DIR": str(gitdir)}):
				self.assertEqual(1, gate.scan_secrets(checkout, "main", binary)[0])


class RealGitleaksSecret(LeakMixin, unittest.TestCase):
	"""Real gitleaks: the log of a found secret names its rule, file and commit, never the value, even when a committed line
	copies gitleaks' own label format and sits in the same match as the key."""
	name = "gitleaks/real-secret"
	marker = REAL_KEY

	@classmethod
	def gitleaks(cls):
		return real_gitleaks()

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


class RealGitleaksClean(unittest.TestCase):
	def test_a_clean_branch_passes(self):
		binary = real_gitleaks()
		RIG.reset()
		RIG.fresh_branch("factory/test-real-clean", pushed=True)
		RIG.commit("clean.txt", "nothing to see\n", "clean")
		rc, out, why = run_gate(binary)
		self.assertEqual((0, ""), (rc, why), out)

	def test_an_ordinary_remote_url_logs_no_error(self):
		binary = real_gitleaks()
		RIG.reset()
		RIG.fresh_branch("factory/test")
		RIG.commit("clean.txt", "nothing to see\n", "clean")
		RIG.git("remote", "set-url", "origin", "deploy@example.test:org/repo.git")
		self.addCleanup(RIG.git, "remote", "set-url", "origin", RIG.remote.as_posix())
		r = gate.run_gitleaks(binary, RIG.root / ".git", [*gate.GITLEAKS_LOG_OPTS, "origin/main..HEAD"])
		self.assertEqual((0, False), (r.returncode, "ERR" in r.stderr), r.stderr)

	def assert_clean(self, files: dict, commits: int = 1):
		binary = real_gitleaks()
		RIG.reset()
		RIG.fresh_branch("factory/test")
		items = list(files.items())
		size = -(-len(items) // commits)
		for i in range(commits):
			for path, text in items[i * size:(i + 1) * size]:
				RIG.write(path, text)
			RIG.git("add", "-A")
			RIG.git("commit", "-q", "-m", f"c{i}")
		self.assertEqual((0, ["== secret scan (before push)"]), gate.scan_secrets(RIG.root, "main", binary))

	def test_ordinary_lock_files_and_images_are_clean(self):
		# Values shaped like those of ordinary files, in pieces so that they do not match here.
		self.assert_clean({
			"go.sum": "golang.org/x/net v0.38.0 h1:" + "vRMAPTMaeGqVhG5QyLJHqNDwecKTomGeqbnfZyKlBI8=\n"
				"golang.org/x/oauth2 v0.37.0 h1:" + "JUlcxA8oAtauLfiH8FX2/FkAWHAdi0QtGCGc+hofE98=\n"
				"golang.org/x/oauth2 v0.37.0/go.mod h1:" + "JUlcxA8oAtauLfiH8FX2/FkAWHAdi0QtGCGc+hofE98=\n",
			"go.work.sum": "golang.org/x/oauth2 v0.37.0 h1:" + "JUlcxA8oAtauLfiH8FX2/FkAWHAdi0QtGCGc+hofE98=\n",
			"gradle.lockfile": "# This is a Gradle generated file for dependency locking.\n"
				"org.apache.logging.log4j:log4j-api:2.26.1=" + "spotbugs\n"
				"org.slf4j:slf4j-api:2.0.17=" + "compileClasspath,spotbugsSlf4j\n"
				"org.slf4j:slf4j-api:2.0.18=" + "spotbugs\nempty=annotationProcessor\n",
			"node_modules/@octokit/auth-token/README.md": 'createTokenAuth("ghp_' + 'PersonalAccessToken01245678900000000");\n'
				'createTokenAuth("ghs_' + 'InstallallationOrActionToken00000000");\n'
				'createTokenAuth("ghu_' + 'InstallationUserToServer000000000000");\n',
			"gradle/verification-metadata.xml": "<trusted-keys>\n"
				'  <trusted-key id="' + '0057FBD7F284A1C1B4F1E891EE6E41E5483F557D" group="org.example"/>\n'
				'  <trusted-key id="' + '0057fbd7f284a1c1b4f1e891ee6e41e5483f557d" group="org.example"/>\n'
				'  <ignored-key id="' + '0057FBD7F284A1C1B4F1E891EE6E41E5483F557D" reason="Key couldn\'t be downloaded"/>\n</trusted-keys>\n',
			"package-lock.json": json.dumps({"packages": {"node_modules/js-tokens": {"version": "4.0.0",
				"resolved": "https://registry.npmjs.org/js-tokens/-/js-tokens-4.0.0.tgz", "integrity": "sha512-" + "RdJUflcE3cUzKiMqQgsCu06" * 3 + "=="}}}, indent=2),
			"yarn.lock": 'js-tokens@^4.0.0:\n  version "4.0.0"\n  resolved "https://registry.yarnpkg.com/js-tokens/-/js-tokens-4.0.0.tgz#' + "19203fb59991df98e3a287050d4647cdeaf32499" + '"\n'
				"  integrity sha512-" + "RdJUflcE3cUzKiMqQgsCu06" * 3 + "==\n",
			"Pipfile.lock": json.dumps({"default": {"django": {"hashes": ["sha256:" + "4a2b6e3f" * 8], "version": "==5.0.1"}}}, indent=4),
			"x.png": b"\x89PNG\r\n\x1a\n" + bytes(range(256)) * 40,
		})

	def test_utf_16_and_utf_32_files_are_clean(self):
		text = "name: d\u00e9mo\r\n\u540d\u524d = \u5024\r\nnothing to see\r\n"
		files = {f"{encoding}.txt": text.encode(encoding) for encoding in ("utf-16", "utf-16-be", "utf-32")}
		self.assert_clean({**files, "appended.txt": b"odd\r\n" + text.encode("utf-16-le")})

	def test_a_utf_16_file_is_clean_with_safe_bare_repository(self):
		with mock.patch.dict(os.environ, SAFE_BARE):
			self.assert_clean({"d.txt": "nothing to see\r\n".encode("utf-16")})

	def test_a_utf_16_file_and_a_commit_text_are_scanned_with_git_dir_set(self):
		"""In a linked worktree, where git gives a hook or an alias an absolute GIT_DIR."""
		binary = real_gitleaks()
		config = RIG.root / ".git" / "config"
		clean, key = "nothing to see\r\n", f'aws_key = "{REAL_KEY}"\r\n'
		for text, message, code in ((clean, "d", 0), (key, "d", 1), (clean, key, 1)):
			with self.subTest(text=text == key, message=message == key), tempfile.TemporaryDirectory() as tmp:
				RIG.reset()
				RIG.fresh_branch("factory/test")
				RIG.commit("d.txt", text.encode("utf-16"), message)
				linked = Path(tmp) / "linked"
				RIG.git("worktree", "add", "-q", "--detach", str(linked))
				self.addCleanup(RIG.git, "worktree", "prune")
				before = config.read_bytes()
				self.addCleanup(config.write_bytes, before)
				with mock.patch.dict(os.environ, {"GIT_DIR": RIG.repo.git("rev-parse", "--absolute-git-dir", cwd=linked).strip()}):
					got = gate.scan_secrets(linked, "main", binary)[0]
				after = config.read_bytes()
				config.write_bytes(before)
				self.assertEqual((code, before), (got, after))

	def test_the_scan_of_a_utf_16_file_writes_no_object_to_the_checkout(self):
		objects = RIG.root / ".git" / "objects"
		RIG.reset()
		RIG.fresh_branch("factory/test")
		RIG.commit("d.txt", "nothing to see\r\n".encode("utf-16"), "d")
		before = sorted(objects.rglob("*"))
		with mock.patch.dict(os.environ, {"GIT_OBJECT_DIRECTORY": str(objects)}):
			self.assertEqual(0, gate.scan_secrets(RIG.root, "main", passing_gitleaks())[0])
		self.assertEqual(before, sorted(objects.rglob("*")))

	def test_a_key_in_an_ordinary_file_is_found_beside_clean_utf_16_text(self):
		binary = real_gitleaks()
		RIG.reset()
		RIG.fresh_branch("factory/test")
		RIG.commit("a.txt", f'aws_key = "{REAL_KEY}"\n', "a")
		RIG.commit("d.txt", "nothing to see\r\n".encode("utf-16"), "d")
		self.assertEqual(1, gate.scan_secrets(RIG.root, "main", binary)[0])

	def test_the_factory_s_own_gitleaks_settings_are_clean(self):
		# The rig's main already holds factory/, so the copy goes elsewhere.
		self.assert_clean({f"settings/{gate.GITLEAKS_DEFAULTS.name}": gate.GITLEAKS_DEFAULTS.read_bytes()})

	def test_ordinary_commit_texts_are_clean(self):
		"""Long and non-ASCII messages, trailers and ids of other commits."""
		binary = real_gitleaks()
		RIG.reset()
		RIG.fresh_branch("factory/test")
		for i, message in enumerate(("Añade la clave de caché\n\n" + "A long line of text. " * 500, "Revert \"x\"\n\nThis reverts commit " + "4a2b6e3f" * 5 + ".",
				"Fix the token count (#12)\n\nCo-authored-by: A B <a@example.test>")):
			RIG.commit("a.txt", f"{i}\n", message)
		self.assertEqual((0, ["== secret scan (before push)"]), gate.scan_secrets(RIG.root, "main", binary))

	def test_a_secret_is_not_made_of_two_files(self):
		"""The end of one file's lines and the start of another's are not read as one line, in one commit or two (git lists
		the newer commit, with the a-files, first)."""
		files = {"b.txt": "Kx7Qm2Lp9Rt4Vw8Yz3Bn6Cd5Fg\n", "config/b.lock": "sha512-" + "RdJUflcE3cUzKiMqQgsCu06" * 3 + "==\n",
			"a.yml": "name: demo\n  secret:\n", "config/a.env": "HOST=example.test\nTOKEN=\n"}
		for commits in (1, 2):
			with self.subTest(commits=commits):
				self.assert_clean(files, commits)

	def test_a_branch_that_only_removes_a_key_is_clean(self):
		binary = real_gitleaks()
		RIG.reset()
		main = RIG.git("rev-parse", "main").strip()
		self.addCleanup(RIG.git, "push", "-q", "-f", "origin", "main")
		self.addCleanup(RIG.git, "checkout", "-q", "-f", "-B", "main", main)
		RIG.git("checkout", "-q", "-f", "main")
		RIG.commit("yarn.lock", f'aws_key = "{REAL_KEY}"\nkept\n', "key on main")
		RIG.git("push", "-q", "origin", "main")
		RIG.fresh_branch("factory/test")
		RIG.commit("yarn.lock", "kept\n", "remove")
		self.assertEqual(0, gate.scan_secrets(RIG.root, "main", binary)[0])

	def test_a_name_on_main_is_clean_when_the_branch_edits_the_file_or_merges_main(self):
		binary = real_gitleaks()
		RIG.reset()
		main = RIG.git("rev-parse", "main").strip()
		self.addCleanup(RIG.git, "push", "-q", "-f", "origin", "main")
		self.addCleanup(RIG.git, "checkout", "-q", "-f", "-B", "main", main)
		RIG.fresh_branch("factory/test")
		RIG.commit("a.txt", "a\n", "a")
		RIG.git("checkout", "-q", "-f", "main")
		RIG.commit(f"{REAL_KEY}.txt", "x\n", "name on main")
		RIG.git("push", "-q", "origin", "main")
		RIG.git("checkout", "-q", "factory/test")
		RIG.git("merge", "-q", "--no-ff", "-m", "merge main", "main")
		RIG.commit(f"{REAL_KEY}.txt", "y\n", "edit")
		self.assertEqual((0, ["== secret scan (before push)"]), gate.scan_secrets(RIG.root, "main", binary))

	def test_ordinary_names_are_clean(self):
		self.assert_clean({"src/auth/token.service.spec.ts": "a\n", "docs/api key = value.md": "b\n", "assets/index-DkX9f2Lq.js": "c\n",
			"añadir/clave.txt": "d\n", "migrations/20261227_add_secret_key.sql": "e\n", "snap/3f786850e387550fdab836ed7e6dc881de23001b.json": "f\n"}, 2)

	def test_a_secret_is_not_made_of_two_names(self):
		self.assert_clean({"api_token=/Zx9qT4mKp7LwB2vN8rJd5hYc3G": "a\n", "b/secret=": "b\n", "c/Kx7Qm2Lp9Rt4Vw8Yz3Bn6Cd5Fg": "c\n"})

	def test_a_key_on_main_in_a_utf_16_file_the_branch_adds_a_line_to_is_clean(self):
		binary = real_gitleaks()
		RIG.reset()
		main = RIG.git("rev-parse", "main").strip()
		self.addCleanup(RIG.git, "push", "-q", "-f", "origin", "main")
		self.addCleanup(RIG.git, "checkout", "-q", "-f", "-B", "main", main)
		RIG.git("checkout", "-q", "-f", "main")
		text = f'aws_key = "{REAL_KEY}"\n'
		RIG.commit("d.txt", text.encode("utf-16"), "key on main")
		RIG.git("push", "-q", "origin", "main")
		RIG.fresh_branch("factory/test")
		RIG.commit("d.txt", (text + "new\n").encode("utf-16"), "add")
		self.assertEqual(0, gate.scan_secrets(RIG.root, "main", binary)[0])


class CleanBranch(unittest.TestCase):
	"""A branch with nothing in it the scan stops passes: it is pushed, the status goes pending, then success."""

	@classmethod
	def setUpClass(cls):
		RIG.reset()
		RIG.fresh_branch("factory/test-clean", pushed=True)
		cls.sha = RIG.commit("clean.txt", "clean\n", "clean")
		cls.rc, cls.out, cls.why = run_gate(passing_gitleaks())

	def test_clean_branch_gate_passes(self):
		"""7. clean branch: gate passes"""
		self.assertEqual((0, ""), (self.rc, self.why))
		log = (RIG.ctx.logs / f"gate-{self.sha[:12]}.log").as_posix()
		self.assertEqual(f"GATE=started {self.sha[:12]} LOG={log}\nGATE=pass LOG={log}\n", self.out)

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
		main = RIG.git("rev-parse", "origin/main").strip()
		self.assertTrue(log.startswith(f"== secret scan (before push)\n== tools/dev/verify.sh from origin/main at {main}\n"), log)
		(line,) = [r for r in RIG.runs() if r["station"] == "gate"]
		self.assertEqual((self.sha, "pass"), (line["ref"], line["result"]))


class PushesTheBranchAlone(unittest.TestCase):
	def test_a_tag_on_the_branch_is_not_pushed(self):
		RIG.reset()
		RIG.fresh_branch("factory/test-tag", pushed=True)
		RIG.commit("clean.txt", "tagged\n", "clean")
		RIG.git("config", "push.followTags", "true")
		self.addCleanup(RIG.git, "config", "--unset", "push.followTags")
		RIG.git("tag", "-a", "v-test", "-m", "note")
		self.addCleanup(RIG.git, "tag", "-d", "v-test")
		rc, out, why = run_gate(passing_gitleaks())
		self.assertEqual((0, ""), (rc, why), out)
		self.assertTrue(RIG.remote_has("factory/test-tag"))
		self.assertEqual("", RIG.git("ls-remote", "--tags", "origin"))

	def test_a_submodule_s_own_branch_is_not_pushed(self):
		rig = BuilderRig()
		self.addCleanup(rig.close)
		rig.fresh_branch("factory/test-sub")
		sub = rig.add_submodule("factory/test-sub")
		rig.git("config", "push.recurseSubmodules", "on-demand")
		with mock.patch.object(gitleaks, "find", return_value=passing_gitleaks()), contextlib.redirect_stdout(io.StringIO()):
			self.assertEqual(0, gate.gate(rig.ctx, rig.forge, rig.root))
		self.assertTrue(rig.remote_has("factory/test-sub"))
		self.assertEqual("", rig.git("ls-remote", sub.as_posix(), "refs/heads/factory/*"))


class PushesTheScannedCommit(unittest.TestCase):
	"""When the branch moves on during the scan, the gate pushes only the commit it scanned, and stops before verify.sh (#323)."""

	@classmethod
	def setUpClass(cls):
		RIG.reset()
		RIG.fresh_branch("factory/test-moved", pushed=True)
		cls.sha = RIG.commit("clean.txt", "clean\n", "clean")
		clean = gate.run_gitleaks

		def commit_during_the_scan(*args, **kw):
			RIG.git("commit", "-q", "--allow-empty", "-m", "later")
			return clean(*args, **kw)
		with mock.patch.object(gate, "run_gitleaks", side_effect=commit_during_the_scan):
			cls.rc, cls.out, cls.why = run_gate(passing_gitleaks())

	def test_the_gate_fails_before_verify_and_says_why(self):
		self.assertEqual((1, ""), (self.rc, self.why), self.out)
		self.assertRegex(self.out, rf"(?m)^GATE=fail:moved \(the branch has moved off {self.sha[:12]}: run the gate again\) LOG=.+-fail-")
		log = (RIG.ctx.logs / f"gate-{self.sha[:12]}.log").read_text(encoding="utf-8")
		self.assertEqual("== secret scan (before push)\n", log)
		self.assertEqual(["fail:moved"], [r["result"] for r in RIG.runs() if r["station"] == "gate"])

	def test_the_remote_holds_only_the_scanned_commit(self):
		self.assertEqual(f"{self.sha}\trefs/heads/factory/test-moved\n", RIG.git("ls-remote", "origin", "refs/heads/factory/test-moved"))
		later = worktree.head(RIG.root)
		self.assertNotEqual(self.sha, later)
		sent = RIG.git("--git-dir", RIG.remote.as_posix(), "cat-file", "--batch-all-objects", "--batch-check=%(objectname)").split()
		self.assertNotIn(later, sent)

	def test_no_commit_gets_a_status(self):
		self.assertEqual({}, RIG.gh.statuses)

	def test_the_output_names_the_commit_that_stayed_here(self):
		self.assertIn(f"factory/test-moved is now at {worktree.head(RIG.root)[:12]}: only {self.sha[:12]} was scanned and pushed", self.out)

	def test_the_branch_still_follows_its_own_branch_on_origin(self):
		self.assertEqual("origin/factory/test-moved", RIG.git("rev-parse", "--abbrev-ref", "factory/test-moved@{u}").strip())


class BranchMovesDuringVerify(unittest.TestCase):
	"""verify.sh ran on files of another commit than the one the gate would call green (#323)."""

	def rig(self, code: int = 0) -> tuple[BuilderRig, str]:
		"""A checkout whose base has a verify.sh that commits, and the commit to gate."""
		rig = BuilderRig(verify=f"git commit -q --allow-empty -m later\nexit {code}")
		self.addCleanup(rig.close)
		rig.fresh_branch("factory/test-moves")
		return rig, rig.commit()

	def states(self, rig: BuilderRig, sha: str) -> list[str]:
		return [s["state"] for s in rig.gh.statuses[sha]]

	def test_the_gate_fails_and_leaves_no_pending_status_whatever_verify_says(self):
		for code in (0, 3):
			with self.subTest(verify_exits=code):
				rig, sha = self.rig(code)
				rc, out, why = run_gate(passing_gitleaks(), rig=rig)
				self.assertEqual((1, ""), (rc, why), out)
				self.assertIn(f"GATE=fail:moved (the branch has moved off {sha[:12]}: run the gate again) LOG=", out)
				self.assertEqual([sha], list(rig.gh.statuses))
				self.assertEqual(["pending", "failure"], self.states(rig, sha))
				self.assertEqual(["fail:moved"], [r["result"] for r in rig.runs() if r["station"] == "gate"])

	def test_a_command_that_runs_the_gate_is_told_the_branch_moved(self):
		rig, _ = self.rig()
		with mock.patch.object(gitleaks, "find", return_value=passing_gitleaks()), contextlib.redirect_stdout(io.StringIO()):
			done = gate.run_on(rig.ctx, rig.forge, rig.root, "factory/test-moves")
		self.assertEqual("fail:moved", done.result)

	def test_a_commit_that_was_green_before_stays_green(self):
		rig, sha = self.rig()
		rig.forge.set_check(sha, CheckState.SUCCESS, "an earlier gate")
		rc, out, _ = run_gate(passing_gitleaks(), rig=rig)
		self.assertEqual(1, rc, out)
		self.assertEqual(["success"], self.states(rig, sha))


class UpstreamNotSet(unittest.TestCase):
	def test_a_git_config_that_fails_is_said(self):
		RIG.reset()
		RIG.fresh_branch("factory/test-upstream", pushed=True)
		RIG.commit("clean.txt", "upstream\n", "clean")
		real = gate.host.git
		for key in ("remote", "merge"):
			def git(repo, *args, key=key, **kw):
				if args[:2] == ("config", f"branch.factory/test-upstream.{key}"):
					return subprocess.CompletedProcess(["git", *args], 255, "", "error: could not lock config file")
				return real(repo, *args, **kw)
			with self.subTest(key), mock.patch.object(gate.host, "git", side_effect=git):
				rc, out, why = run_gate(passing_gitleaks())
				self.assertEqual((0, ""), (rc, why), out)
				self.assertIn(f"could not set branch.factory/test-upstream.{key}", out)
				self.assertIn("could not lock config file", out)


class BadGitConfigCount(unittest.TestCase):
	def test_the_gate_command_stops_with_a_scanner_error(self):
		"""The real command: git refuses the value before the gate has a checkout or a log."""
		for count in ("abc", "-1"):
			with self.subTest(count):
				r = subprocess.run([sys.executable, "-I", str(FACTORY_DIR / "py" / "run.py"), "gate"], cwd=FACTORY_DIR, capture_output=True,
					text=True, env={**os.environ, "GIT_CONFIG_COUNT": count})
				self.assertEqual(1, r.returncode)
				self.assertRegex(r.stdout, r"\AGATE=fail:scanner \(not pushed\): GIT_CONFIG_COUNT .*run the gate again\n\Z")
				self.assertEqual("", r.stderr)


class ScansTheCommitItPushes(unittest.TestCase):
	"""The scan reads the commit the gate read at the start, also when the branch is rewritten before the scan begins."""

	def test_a_branch_rewritten_before_the_scan_is_scanned_as_it_was_read(self):
		binary = real_gitleaks()
		RIG.reset()
		RIG.fresh_branch("factory/test-rewritten", pushed=True)
		RIG.commit("d.txt", f'aws_key = "{REAL_KEY}"\n', "d")

		def rewrite_the_branch(ctx):
			RIG.git("reset", "-q", "--hard", "main")
			RIG.commit("clean.txt", "clean\n", "clean")
			return binary
		out = io.StringIO()
		with mock.patch.object(gitleaks, "find", side_effect=rewrite_the_branch), contextlib.redirect_stdout(out):
			rc = gate.gate(RIG.ctx, RIG.forge, RIG.root)
		self.assertEqual(1, rc, out.getvalue())
		self.assertIn("GATE=fail:secret (not pushed)", out.getvalue())
		self.assertFalse(RIG.remote_has("factory/test-rewritten"))


class OnlyTheGatePushes(unittest.TestCase):
	def test_no_other_code_pushes_a_branch(self):
		"""Every push of a work branch goes through gate.scan_and_push. evidence.sh sends QA's images to a branch of their own."""
		pushes = Counter()
		for folder in ("bin", "py"):
			for path in (FACTORY_DIR / folder).rglob("*"):
				if path.is_file() and path.suffix not in (".pyc", ".toml"):
					found = re.findall(r"""["']push["']|\bgit\b[^|;&\n]*\spush\b""", path.read_text(encoding="utf-8", errors="replace"))
					pushes[path.relative_to(FACTORY_DIR).as_posix()] += len(found)
		name_of_the_push_command = {"py/line/__init__.py": 1, "py/line/push.py": 1}
		self.assertEqual({"py/line/gate.py": 1, "bin/evidence.sh": 1} | name_of_the_push_command, dict(+pushes))


class VerifyFailsTest(unittest.TestCase):
	@classmethod
	def setUpClass(cls):
		cls.rig = BuilderRig(verify="echo verify-said-boom\necho and-on-stderr >&2\nexit 3")
		cls.addClassCleanup(cls.rig.close)
		cls.rig.fresh_branch("factory/test-fail")
		cls.sha = cls.rig.commit()
		cls.rc, cls.out, cls.why = run_gate(passing_gitleaks(), rig=cls.rig)

	def test_the_gate_fails_with_the_log_name_and_the_tail(self):
		self.assertEqual(1, self.rc, self.why)
		self.assertIn("GATE=fail:verify LOG=", self.out)
		self.assertIn("verify-said-boom", self.out)

	def test_both_streams_are_in_the_log_in_order(self):
		log = next(self.rig.ctx.logs.glob(f"gate-{self.sha[:12]}-fail-*.log")).read_text(encoding="utf-8")
		self.assertLess(log.index("verify-said-boom"), log.index("and-on-stderr"))

	def test_the_branch_was_pushed_and_the_status_is_failure_naming_the_kept_log(self):
		self.assertTrue(self.rig.remote_has("factory/test-fail"))
		rows = self.rig.gh.statuses[self.sha]
		self.assertEqual(["pending", "failure"], [s["state"] for s in rows])
		kept = next(self.rig.ctx.logs.glob(f"gate-{self.sha[:12]}-fail-*.log"))
		self.assertEqual(f"failed: verify · log {kept.name}", rows[1]["description"])

	def test_the_run_log_says_fail_verify_with_the_kept_log(self):
		(line,) = [r for r in self.rig.runs() if r["station"] == "gate"]
		self.assertEqual(("fail:verify", "failed"), (line["result"], line["outcome"]))
		self.assertIn("-fail-", line["note"])


class BaseScriptTest(unittest.TestCase):
	"""The gate judges the branch's files with the base branch's verify.sh, never with the branch's own copy (#159)."""
	AFTER_MERGE = "this branch changes tools/dev/verify.sh: the change takes effect only after it merges"

	def rig(self, verify: str | None) -> BuilderRig:
		rig = BuilderRig(verify=verify)
		self.addCleanup(rig.close)
		rig.fresh_branch("factory/test-base")
		return rig

	def test_a_branch_that_weakens_the_script_is_judged_by_the_base_s(self):
		rig = self.rig("echo base-says-no; exit 1")
		rig.commit("tools/dev/verify.sh", "#!/bin/sh\nexit 0\n", "always green")
		rc, out, why = run_gate(passing_gitleaks(), rig=rig)
		self.assertEqual((1, ""), (rc, why), out)
		self.assertIn("GATE=fail:verify LOG=", out)
		self.assertIn("base-says-no", out)
		self.assertIn(self.AFTER_MERGE, out)

	def test_the_script_finds_the_branch_s_files_from_its_own_path(self):
		rig = self.rig('cd "$(dirname "$0")/../.." && echo "args=$# $(cat "only on branch.txt")"')
		rig.commit("only on branch.txt", "the branch's file\n")
		rc, out, why = run_gate(passing_gitleaks(), rig=rig)
		self.assertEqual((0, ""), (rc, why), out)
		self.assertIn("args=0 the branch's file", all_gate_logs(rig))
		self.assertNotIn(self.AFTER_MERGE, out)
		self.assertEqual("", rig.git("status", "--porcelain", "--", "tools"))

	def test_the_script_is_the_one_just_merged_and_the_log_names_its_commit(self):
		rig = self.rig("exit 1")
		rig.git("checkout", "-q", "-f", "main")
		merged = rig.commit("tools/dev/verify.sh", "#!/bin/sh\necho just-merged\n", "a new script on main")
		rig.git("push", "-q", "origin", "main")
		rig.git("update-ref", "refs/remotes/origin/main", "main~1")  # as before another clone's push: only a fetch moves it
		rig.git("checkout", "-q", "-f", "factory/test-base")
		rig.commit()
		rc, out, why = run_gate(passing_gitleaks(), rig=rig)
		self.assertEqual((0, ""), (rc, why), out)
		self.assertIn(f"== tools/dev/verify.sh from origin/main at {merged}\njust-merged\n", all_gate_logs(rig))
		self.assertNotIn(self.AFTER_MERGE, out)

	def assert_the_base_s_script_ran(self, rig: BuilderRig):
		rc, out, why = run_gate(passing_gitleaks(), rig=rig)
		self.assertEqual((1, ""), (rc, why), out)
		self.assertIn("GATE=fail:verify LOG=", out)
		self.assertIn("base-says-no", out)

	def test_a_tracking_ref_the_fetch_does_not_write_is_not_the_base(self):
		rig = self.rig("echo base-says-no; exit 1")
		rig.commit("tools/dev/verify.sh", "#!/bin/sh\nexit 0\n", "always green")
		rig.git("config", "remote.origin.fetch", "+refs/heads/*:refs/remotes/elsewhere/*")
		rig.git("update-ref", "refs/remotes/origin/main", "HEAD")
		self.assert_the_base_s_script_ran(rig)

	def test_a_replaced_object_is_not_the_base_s_script(self):
		rig = self.rig("echo base-says-no; exit 1")
		rig.commit("green.sh", "#!/bin/sh\nexit 0\n")
		rig.git("replace", "HEAD:tools/dev/verify.sh", "HEAD:green.sh")
		self.assert_the_base_s_script_ran(rig)

	# main's newer script, which calls a file that only main has; its output ends in the middle of a line.
	CALLS_A_NEW_FILE = '#!/bin/sh\ncd "$(dirname "$0")/../.." && sh tools/dev/new-check.sh || { printf red; exit 1; }\n'

	def behind(self, verify: str, path: str, text: str) -> BuilderRig:
		"""On a branch with a commit of its own, after main got `path`; origin/main here is still from before that."""
		rig = self.rig(verify)
		rig.commit()
		rig.git("checkout", "-q", "-f", "main")
		rig.write("tools/dev/new-check.sh", "exit 0\n")
		rig.commit(path, text, "main moves on")
		rig.git("push", "-q", "origin", "main")
		rig.git("update-ref", "refs/remotes/origin/main", "main~1")  # as before another clone's push: only a fetch moves it
		rig.git("config", "remote.origin.fetch", "+refs/heads/*:refs/remotes/elsewhere/*")
		rig.git("checkout", "-q", "-f", "factory/test-base")
		return rig

	def merge_note(self, base: str = "main") -> str:
		return (f"{base}'s tools/dev/verify.sh has changed since this branch last had {base}: merge origin/{base} into the branch, "
			"then run the gate again\n")

	def failed(self, rig: BuilderRig) -> tuple[str, str]:
		"""What a gate that fails in verify.sh printed, and the log it names."""
		rc, out, why = run_gate(passing_gitleaks(), rig=rig)
		self.assertEqual((1, ""), (rc, why), out)
		return out, Path(re.search(r"^GATE=fail:verify LOG=(.+)$", out, re.M)[1]).read_text(encoding="utf-8")

	def test_a_branch_without_the_base_s_newer_script_is_told_to_merge_and_passes_after_it(self):
		rig = self.behind("exit 0", "tools/dev/verify.sh", self.CALLS_A_NEW_FILE)
		out, log = self.failed(rig)
		self.assertRegex(out, r"GATE=fail:verify LOG=.+\n" + re.escape(self.merge_note()))
		self.assertTrue(log.endswith("\nred\n" + self.merge_note()), log)
		rig.git("merge", "-q", "--no-edit", "main")
		rc, out, why = run_gate(passing_gitleaks(), rig=rig)
		self.assertEqual((0, ""), (rc, why), out)
		self.assertNotIn("merge origin/", out)

	def test_the_note_names_the_project_s_own_base_branch(self):
		rig = self.behind("exit 0", "tools/dev/verify.sh", self.CALLS_A_NEW_FILE)
		rig.git("push", "-q", "origin", "main:refs/heads/trunk")
		rig.git("update-ref", "refs/remotes/origin/trunk", "main")  # as after a fetch: the rules are read from there (#265)
		rig.repo.append_config('FACTORY_BASE="trunk"\n')
		rig.ctx = rig.repo.ctx()
		rig.commit("more-work.txt")
		out, log = self.failed(rig)
		self.assertIn(self.merge_note("trunk"), out)
		self.assertIn(self.merge_note("trunk"), log)

	def test_a_branch_that_changes_the_script_too_gets_both_notes(self):
		rig = self.behind("exit 0", "tools/dev/verify.sh", self.CALLS_A_NEW_FILE)
		rig.commit("tools/dev/verify.sh", "#!/bin/sh\nexit 0\n# the branch's own\n", "the branch's own change")
		for text in self.failed(rig):
			self.assertIn(self.AFTER_MERGE, text)
			self.assertIn(self.merge_note(), text)

	def test_a_failure_the_base_s_script_did_not_bring_has_no_merge_note(self):
		up_to_date = self.behind("exit 0", "tools/dev/verify.sh", "#!/bin/sh\nexit 1\n")
		up_to_date.git("merge", "-q", "--no-edit", "main")
		for case, rig in (("has main's newest script", up_to_date), ("main moved elsewhere", self.behind("exit 1", "other.txt", "x\n"))):
			with self.subTest(case):
				for text in self.failed(rig):
					self.assertNotIn("merge origin/", text)

	def test_a_branch_behind_the_base_s_script_that_passes_is_told_nothing(self):
		rig = self.behind("exit 1", "tools/dev/verify.sh", "#!/bin/sh\nexit 0\n")
		rc, out, why = run_gate(passing_gitleaks(), rig=rig)
		self.assertEqual((0, ""), (rc, why), out)
		self.assertNotIn("merge origin/", out + all_gate_logs(rig))

	def test_a_comparison_that_fails_leaves_the_failed_gate_as_it_is(self):
		rig = self.behind("exit 0", "tools/dev/verify.sh", self.CALLS_A_NEW_FILE)
		real = host.git

		def no_diff(repo, *args, **kw):
			return subprocess.CompletedProcess(args, 128, "", "fatal") if args[0] == "diff" else real(repo, *args, **kw)
		with mock.patch.object(gate.host, "git", side_effect=no_diff):
			for text in self.failed(rig):
				self.assertNotIn("merge origin/", text)

	def test_a_tag_with_the_base_s_name_is_not_the_base(self):
		rig = self.rig("exit 0")
		rig.git("push", "-q", "origin", "main:refs/tags/main")
		rig.git("checkout", "-q", "-f", "main")
		rig.commit("tools/dev/verify.sh", "#!/bin/sh\necho base-says-no; exit 1\n", "a stricter script on main")
		rig.git("push", "-q", "origin", "HEAD:refs/heads/main")
		rig.git("update-ref", "refs/remotes/origin/main", "HEAD~1")  # as before another clone's push: only a fetch moves it
		rig.fresh_branch("factory/test-base")
		rig.commit()
		self.assert_the_base_s_script_ran(rig)

	def test_a_script_that_asks_whether_it_is_sourced_runs_its_checks(self):
		rig = self.rig("(return 0 2>/dev/null) && { echo sourced; return 0; }\necho base-says-no; exit 1")
		rig.commit()
		self.assert_the_base_s_script_ran(rig)

	def test_a_script_that_reads_bash_source_is_refused(self):
		for script in ('main() { exit 1; }\nif [[ "${BASH_SOURCE[0]}" == "$0" ]]; then main "$@"; fi',
				'cd "$(dirname "${BASH_SOURCE[0]}")/../.."; [ -d tools ] || exit 0; exit 1'):
			with self.subTest(script):
				rig = self.rig(script)
				sha = rig.commit()
				rc, out, why = run_gate(passing_gitleaks(), rig=rig)
				self.assertEqual((1, ""), (rc, why), out)
				self.assertIn("GATE=fail:verify-source (not pushed) LOG=", out)
				self.assertIn("BASH_SOURCE", out)
				self.assertNotIn(sha, rig.gh.statuses)

	def test_a_base_without_the_script_fails_and_the_branch_s_copy_does_not_run(self):
		rig = self.rig(None)
		sha = rig.commit("tools/dev/verify.sh", "#!/bin/sh\necho branch-copy-ran\n", "the first script")
		rc, out, why = run_gate(passing_gitleaks(), rig=rig)
		self.assertEqual((1, ""), (rc, why), out)
		self.assertIn("GATE=fail:verify-source (not pushed) LOG=", out)
		self.assertIn("origin/main has no tools/dev/verify.sh", out)
		self.assertNotIn("branch-copy-ran", all_gate_logs(rig))
		self.assertNotIn(sha, rig.gh.statuses)

	def test_a_base_that_cannot_be_read_fails_with_git_s_reason(self):
		RIG.reset()
		RIG.fresh_branch("factory/test-unread", pushed=True)
		sha = RIG.commit()
		with mock.patch.object(gate.host, "read_base", side_effect=host.GitError("git fetch failed: cannot lock ref")):
			rc, out, why = run_gate(passing_gitleaks())
		self.assertEqual((1, ""), (rc, why), out)
		self.assertIn("GATE=fail:verify-source (not pushed) LOG=", out)
		self.assertIn("cannot lock ref", out)
		self.assertNotIn(sha, RIG.gh.statuses)


# One gate as its own process, for the cases where gates overlap, die, or write to a real file. Its forge keeps each check as a
# line of a file the gates share, so a gate sees what another one posted. argv: factory/, workspace, gitleaks, checks file.
GATE_PROCESS = """
import json, sys
from pathlib import Path
from unittest import mock
from factory import context
from factory.errors import Die
from factory.ports import CheckState
from line import gate, gitleaks
factory, workspace, binary, checks = sys.argv[1:]
class Forge:
	def set_check(self, sha, state, description):
		with open(checks, "a", encoding="utf-8") as f:
			f.write(json.dumps([sha, state.value, description]) + "\\n")
	def check(self, sha):
		rows = [json.loads(x) for x in open(checks, encoding="utf-8")]
		return CheckState(next((r[1] for r in reversed(rows) if r[0] == sha), CheckState.NONE))
try:
	with mock.patch.object(gitleaks, "find", return_value=binary):
		sys.exit(gate.gate(context.load(Path(factory)), Forge(), Path(workspace)))
except Die as e:
	print(f"factory: {e}", file=sys.stderr)
	sys.exit(1)
"""
# Says who runs it, then waits for the test's go: <who>.go to pass, <who>.bad to fail.
WAITING_VERIFY = """echo "begin $WHO"
: > "$SIGNALS/$WHO.up"
until [ -e "$SIGNALS/$WHO.go" ] || [ -e "$SIGNALS/$WHO.bad" ]; do sleep 0.1; done
if [ -e "$SIGNALS/$WHO.bad" ]; then echo "boom $WHO"; code=3; else echo "end $WHO"; code=0; fi
: > "$SIGNALS/$WHO.done"
exit $code
"""


class OverlappingGatesTest(unittest.TestCase):
	"""Two gates at once (#196): one per workspace, a log of its own for each, and no verdict from a workspace that is gone."""

	def setUp(self):
		self.rig = BuilderRig(verify=WAITING_VERIFY)
		self.addCleanup(self.rig.close)
		self.signals = self.rig.repo.tmp / f"signals-{self._testMethodName}"
		self.signals.mkdir()
		self.checks = self.signals / "checks.jsonl"
		self.checks.touch()
		self.rig.fresh_branch("factory/test-overlap", pushed=True)
		self.sha = self.rig.commit()
		self.gitleaks = passing_gitleaks()

	def second_workspace_on_the_commit(self, name: str = "other-workspace") -> Path:
		path = self.rig.repo.tmp / name
		self.rig.quietly("push", "-q", "origin", "--delete", "factory/test-other")
		self.rig.git("worktree", "add", "-q", "-B", "factory/test-other", str(path), self.sha)
		self.addCleanup(self.rig.quietly, "worktree", "prune")
		self.addCleanup(shutil.rmtree, path, True)
		return path

	def start(self, who: str, workspace: Path | None = None) -> subprocess.Popen:
		"""A gate whose output goes to <who>.out, as a builder starts it in the background."""
		env = {**os.environ, "WHO": who, "SIGNALS": self.signals.as_posix(),
			"PYTHONPATH": os.pathsep.join([str(Path(host.__file__).parent.parent), os.environ.get("PYTHONPATH", "")])}
		with open(self.signals / f"{who}.out", "wb") as out:
			p = subprocess.Popen([sys.executable, "-c", GATE_PROCESS, str(self.rig.repo.factory), str(workspace or self.rig.root), self.gitleaks,
				str(self.checks)], cwd=self.rig.repo.tmp, env=env, stdout=out, stderr=subprocess.STDOUT)
		self.addCleanup(self.end, who, p)
		return p

	def end(self, who: str, p: subprocess.Popen) -> None:
		self.signal(who, "go")
		if (self.signals / f"{who}.up").exists():
			self.wait_for(who, "done")  # a killed gate's verify.sh lives on, in the folder the next test uses
		p.kill()
		p.wait()

	def signal(self, who: str, what: str) -> None:
		(self.signals / f"{who}.{what}").touch()

	def wait_for(self, who: str, what: str) -> None:
		deadline = time.monotonic() + 60
		while not (self.signals / f"{who}.{what}").exists():
			self.assertLess(time.monotonic(), deadline, f"no {who}.{what}; the gate said: {self.out(who)}")
			time.sleep(0.05)

	def finish(self, who: str, p: subprocess.Popen, what: str = "go") -> int:
		self.signal(who, what)
		return p.wait(timeout=60)

	def out(self, who: str) -> str:
		return (self.signals / f"{who}.out").read_text(encoding="utf-8", errors="replace")

	def reported_log(self, who: str) -> Path:
		return Path(re.findall(r"^GATE=(?:pass|fail:\S+) LOG=(.+)$", self.out(who), re.M)[-1])

	def states(self) -> list[str]:
		return [json.loads(x)[1] for x in self.checks.read_text(encoding="utf-8").splitlines()]

	def results(self) -> list[str]:
		return [r["result"] for r in self.rig.runs() if r["station"] == "gate"]

	def test_two_workspaces_on_one_commit_each_keep_their_own_log(self):
		a = self.start("a")
		self.wait_for("a", "up")
		b = self.start("b", self.second_workspace_on_the_commit())
		self.wait_for("b", "up")
		self.assertEqual(0, self.finish("a", a), self.out("a"))
		self.assertEqual(1, self.finish("b", b, "bad"), self.out("b"))
		main = self.rig.git("rev-parse", "origin/main").strip()
		head = f"== secret scan (before push)\n== tools/dev/verify.sh from origin/main at {main}\n"
		self.assertEqual(head + "begin a\nend a\n", self.reported_log("a").read_text(encoding="utf-8"))
		failed = self.reported_log("b").read_text(encoding="utf-8")
		self.assertEqual(head + "begin b\nboom b\n", failed)
		self.assertTrue(self.out("b").endswith(failed), self.out("b"))

	def test_a_second_gate_in_a_workspace_is_refused_and_touches_nothing(self):
		a = self.start("a")
		self.wait_for("a", "up")
		started = re.fullmatch(rf"GATE=started {self.sha[:12]} LOG=(.+)\n", self.out("a"))
		self.assertTrue(started, self.out("a"))
		before = (all_gate_logs(self.rig), self.states(), self.results())
		b = self.start("b")
		self.signal("b", "go")
		self.assertEqual(1, b.wait(timeout=60))
		self.assertRegex(self.out("b"), r"\Afactory: another gate has been running in this workspace since \d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ.*GATE=")
		self.assertEqual(before, (all_gate_logs(self.rig), self.states(), self.results()))
		self.assertEqual(0, self.finish("a", a), self.out("a"))
		self.assertEqual(Path(started[1]), self.reported_log("a"))
		self.assertEqual((["pending", "success"], ["pass"]), (self.states(), self.results()))

	def test_escalate_is_refused_while_a_gate_runs_and_works_after_it(self):
		"""#323: the gate would post its status on a commit the branch has already left."""
		self.rig.git("branch", "-M", "factory/7-overlap")
		self.rig.quietly("push", "-q", "origin", "--delete", "factory/7-overlap")
		self.rig.gh.add_issue(number=7, title="Add the thing", labels=["factory:building", "builder:sonnet"])
		self.rig.gh.add_pr(number=8, labels=["factory:building", "builder:sonnet"], branch="factory/7-overlap", body="Closes #7")

		def hand_over(pr: str = "") -> str:
			with mock.patch.object(gitleaks, "find", return_value=self.gitleaks), contextlib.redirect_stdout(io.StringIO()):
				return escalate.escalate(self.rig.ctx, self.rig.tracker, self.rig.forge, "7", "stuck", pr, self.rig.root)
		a = self.start("a")
		self.wait_for("a", "up")
		for pr in ("", "8"):
			with self.subTest(pr=pr), self.assertRaisesRegex(Die, "another gate has been running in this workspace since"):
				hand_over(pr)
		self.assertEqual([], [c for verb in ("POST", "PATCH", "PUT", "DELETE") for c in self.rig.gh.called(verb)])
		self.assertEqual({"factory:building", "builder:sonnet"}, self.rig.gh.labels(7))
		self.assertEqual(0, self.finish("a", a), self.out("a"))
		self.assertEqual("8", hand_over())
		self.assertIn("factory:rework", self.rig.gh.labels(8))

	def test_a_refused_gate_names_when_the_running_one_started(self):
		earlier_gates_lock = self.rig.ctx.state_dir / f"gate-{self.rig.root.name}.lock"
		earlier_gates_lock.touch()
		os.utime(earlier_gates_lock, (0, 0))
		before = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
		a = self.start("a")
		self.wait_for("a", "up")
		b = self.start("b")
		self.assertEqual(1, b.wait(timeout=60))
		self.assertLessEqual(before, re.search(r"since (\S+Z):", self.out("b"))[1], self.out("b"))
		self.assertEqual(0, self.finish("a", a), self.out("a"))

	def test_a_killed_gate_does_not_block_the_next(self):
		a = self.start("a")
		self.wait_for("a", "up")
		a.kill()
		a.wait()
		b = self.start("b")
		self.assertEqual(0, self.finish("b", b), self.out("b"))

	def test_a_real_failure_turns_a_green_commit_red(self):
		self.assertEqual(0, self.finish("a", self.start("a")), self.out("a"))
		b = self.start("b", self.second_workspace_on_the_commit())
		self.assertEqual(1, self.finish("b", b, "bad"), self.out("b"))
		self.assertIn("GATE=fail:verify LOG=", self.out("b"))
		self.assertEqual(["pending", "success", "failure"], self.states())

	def test_a_gate_whose_workspace_is_deleted_leaves_the_check_green(self):
		"""Cleanup empties the folder and cannot remove it while the gate runs in it (#138)."""
		self.assertEqual(0, self.finish("a", self.start("a")), self.out("a"))
		other = self.second_workspace_on_the_commit()
		b = self.start("b", other)
		self.wait_for("b", "up")
		for child in other.iterdir():
			shutil.rmtree(child) if child.is_dir() else child.unlink()
		self.assertEqual(1, self.finish("b", b, "bad"), self.out("b"))
		self.assertEqual("success", self.states()[-1])
		self.assertIn("GATE=fail:workspace-gone LOG=", self.out("b"))
		self.assertIn(f"the workspace is gone: {other}", self.reported_log("b").read_text(encoding="utf-8"))
		self.assertEqual(["pass", "fail:workspace-gone"], self.results())

	def test_cleanup_waits_for_the_gate_before_it_deletes_the_workspace(self):
		"""#138: the end of a run finds a gate still running in its workspace."""
		ws = self.second_workspace_on_the_commit("bot-builder")
		a = self.start("a", ws)
		self.wait_for("a", "up")
		out = io.StringIO()
		with ThreadPoolExecutor(1) as pool:
			cleaned = pool.submit(cleanup.run, self.rig.ctx, [str(ws)], main=self.rig.root, here=self.rig.repo.tmp, out=out, err=out, orca=FakeOrca())
			try:
				deadline = time.monotonic() + 60
				while "waiting for the gate" not in out.getvalue():
					self.assertLess(time.monotonic(), deadline, out.getvalue())
					time.sleep(0.05)
				self.assertTrue((ws / ".git").exists())
			finally:  # also lets the cleanup end
				rc = self.finish("a", a)
			self.assertEqual((0, 0), (rc, cleaned.result(timeout=60)), self.out("a") + out.getvalue())
		self.assertFalse(ws.exists())
		self.assertEqual((["pending", "success"], ["pass"]), (self.states(), self.results()))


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
		rc, _, why = run_gate(passing_gitleaks())
		self.assertEqual(1, rc)
		self.assertIn("do not run the gate on main", why)
		self.assertEqual({}, RIG.gh.statuses)

	def test_not_without_a_branch(self):
		RIG.fresh_branch("factory/test-detached")
		RIG.commit("d.txt", "d\n", "d")
		RIG.git("checkout", "-q", "--detach")
		logs = set(RIG.ctx.logs.glob("gate-*"))
		rc, out, why = run_gate(passing_gitleaks())
		self.assertEqual((1, "", "no branch is checked out: nothing pushed"), (rc, out, why))
		self.assertEqual(logs, set(RIG.ctx.logs.glob("gate-*")))
		self.assertFalse(RIG.remote_has("HEAD"))

	def test_not_with_uncommitted_changes(self):
		RIG.fresh_branch("factory/test-dirty")
		sha = RIG.commit("d.txt", "d\n", "d")
		RIG.write("d.txt", "changed\n")
		rc, _, why = run_gate(passing_gitleaks())
		self.assertEqual((1, "uncommitted changes"), (rc, why))
		self.assertFalse(RIG.remote_has("factory/test-dirty"))
		self.assertNotIn(sha, RIG.gh.statuses)

	def test_a_push_that_fails_stops_before_any_status_and_says_why(self):
		RIG.fresh_branch("factory/test-nopush")
		RIG.commit("n.txt", "n\n", "n")
		with mock.patch.object(gate.host, "git", side_effect=self.fail_push(gate.host.git)):
			rc, _, why = run_gate(passing_gitleaks())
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
		rc, _, why = run_gate(passing_gitleaks())
		self.assertEqual(1, rc)
		self.assertIn("could not write the gate status", why)

	def test_a_status_that_cannot_be_read_is_an_error_not_a_pass(self):
		RIG.fresh_branch("factory/test-unread", pushed=True)
		RIG.commit("u.txt", "u\n", "u")
		RIG.gh.fail("GET", "statuses", 500)
		rc, _, why = run_gate(passing_gitleaks())
		self.assertEqual(1, rc)
		self.assertIn("could not read the gate status", why)

	def test_a_gate_command_takes_no_arguments(self):
		with self.assertRaises(Usage):
			gate.run(RIG.ctx, RIG.tracker, RIG.forge, ["x"])


if __name__ == "__main__":
	unittest.main()
