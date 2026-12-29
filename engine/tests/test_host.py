"""write_atomic while another process holds the file. On Windows a virus scanner or indexer that opens a file just after it
was written makes the next rename over it fail with "Access is denied" for some milliseconds (#105)."""
from __future__ import annotations

import os
import socket
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from factory import host
from factorytest import TempRepo


class WriteAtomicTest(unittest.TestCase):
	def setUp(self):
		tmp = tempfile.TemporaryDirectory()
		self.addCleanup(tmp.cleanup)
		self.file = Path(tmp.name) / "qa.lease"
		self.file.write_text("old", encoding="utf-8")

	def write(self, refusals: int, windows: bool = True) -> None:
		"""write_atomic("new") on a machine that refuses the first `refusals` renames, with a clock that only sleep moves."""
		clock, left, real = [0.0], [refusals], os.replace

		def replace(src, dst):
			if left[0] > 0:
				left[0] -= 1
				raise PermissionError(13, "Access is denied", str(dst))
			real(src, dst)

		def sleep(seconds):
			clock[0] += seconds

		with mock.patch.object(host, "WINDOWS", windows), mock.patch.object(os, "replace", replace), \
				mock.patch.object(host.time, "sleep", sleep), mock.patch.object(host.time, "monotonic", lambda: clock[0]):
			host.write_atomic(self.file, "new")

	def test_a_file_held_for_a_moment_is_still_written(self):
		self.write(refusals=3)
		self.assertEqual("new", self.file.read_text(encoding="utf-8"))

	def test_a_file_that_stays_refused_raises_and_keeps_the_old_text(self):
		with self.assertRaises(PermissionError):
			self.write(refusals=10**6)
		self.assertEqual("old", self.file.read_text(encoding="utf-8"))

	def test_elsewhere_a_refusal_is_final(self):
		with self.assertRaises(PermissionError):
			self.write(refusals=1, windows=False)


class ReadBaseTest(unittest.TestCase):
	@classmethod
	def setUpClass(cls):
		cls.repo = TempRepo()
		cls.addClassCleanup(cls.repo.close)
		cls.repo.publish()
		(cls.repo.root / "f.txt").write_bytes(b"new\r\n\xff\n")
		cls.repo.git("-c", "core.autocrlf=false", "add", "f.txt")
		cls.repo.git("commit", "-qm", "f")
		cls.sha = cls.repo.git("rev-parse", "HEAD").strip()
		cls.repo.git("push", "-q", "origin", "main")

	def setUp(self):
		self.repo.git("update-ref", "refs/remotes/origin/main", "main~1")  # as before another clone's push: only a fetch moves it

	def read(self, path: str, refusals: int = 0):
		left, real = [refusals], host.git

		def git(repo, *args, **kw):
			if args[0] == "fetch" and left[0] > 0:
				left[0] -= 1
				return real(repo, "fetch", "-q", "no-such-remote", **kw)
			return real(repo, *args, **kw)

		with mock.patch.object(host, "git", git), mock.patch.object(host.time, "sleep"):
			return host.read_base(self.repo.root, "main", path)

	def test_the_file_comes_byte_for_byte_from_the_commit_just_fetched(self):
		self.assertEqual((self.sha, b"new\r\n\xff\n"), self.read("f.txt"))

	def test_a_file_the_base_lacks_is_none_not_an_error(self):
		self.assertEqual((self.sha, None), self.read("no such file.txt"))

	def test_the_commit_is_the_remote_s_when_the_fetch_leaves_the_tracking_ref(self):
		self.repo.git("config", "remote.origin.fetch", "+refs/heads/*:refs/remotes/elsewhere/*")
		self.addCleanup(self.repo.git, "config", "remote.origin.fetch", "+refs/heads/*:refs/remotes/origin/*")
		self.assertEqual((self.sha, b"new\r\n\xff\n"), self.read("f.txt"))

	def test_the_commit_is_the_branch_s_when_a_tag_has_its_name(self):
		self.repo.git("push", "-q", "origin", "main~1:refs/tags/main")
		self.addCleanup(self.repo.git, "push", "-q", "origin", ":refs/tags/main")
		self.assertEqual((self.sha, b"new\r\n\xff\n"), self.read("f.txt"))

	def test_the_file_is_the_stored_one_when_the_object_is_replaced(self):
		self.repo.git("replace", "main:f.txt", "main:factory/config.sh")
		self.addCleanup(self.repo.git, "replace", "-d", self.repo.git("rev-parse", "main:f.txt").strip())
		self.assertEqual((self.sha, b"new\r\n\xff\n"), self.read("f.txt"))

	def test_another_fetch_in_the_same_worktree_does_not_change_the_commit(self):
		real = host.git

		def git(repo, *args, **kw):
			r = real(repo, *args, **kw)
			if args[0] == "fetch":
				real(repo, "fetch", "-q", "origin", "refs/heads/other", check=True)
			return r

		self.repo.git("push", "-q", "origin", "main~1:refs/heads/other")
		with mock.patch.object(host, "git", git):
			self.assertEqual(self.sha, host.read_base(self.repo.root, "main", "f.txt")[0])
		self.assertEqual("", self.repo.git("for-each-ref", "refs/factory"))

	def test_three_refused_fetches_are_tried_again(self):
		self.assertEqual(self.sha, self.read("f.txt", refusals=3)[0])

	def test_a_fourth_refusal_stops_with_git_s_reason(self):
		with self.assertRaisesRegex(host.GitError, "no-such-remote"):
			self.read("f.txt", refusals=4)


class FetchTimeoutTest(unittest.TestCase):
	def test_a_server_that_never_answers_is_given_up_at_the_timeout(self):
		"""Over http, git leaves the talking to a second program, which outlives it (#88)."""
		with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp, socket.create_server(("127.0.0.1", 0)) as silent:
			subprocess.run(["git", "init", "-q", tmp], check=True)
			subprocess.run(["git", "-C", tmp, "remote", "add", "origin", f"http://127.0.0.1:{silent.getsockname()[1]}/x.git"], check=True)
			begin = time.monotonic()
			with self.assertRaises(host.GitTimeout):
				host.fetch_base(tmp, "main", timeout=1)
			self.assertLess(time.monotonic() - begin, 10)


if __name__ == "__main__":
	unittest.main()
