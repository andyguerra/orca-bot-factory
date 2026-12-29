"""has-orca-news (#46): the weekly Improver's precheck over Orca's releases (a fake GitHub transport) and the upstream
remote (real git, with local bare repos as origin and upstream)."""
from __future__ import annotations

import json
import socket
import subprocess
import threading
import time
import unittest
from datetime import datetime, timezone

from factory import github, has_orca_news, host
from factory.errors import Usage
from factorytest import TempRepo

NOW = datetime(2026, 12, 14, 12, 0, 0, tzinfo=timezone.utc)


def release(tag: str, published: str = "2026-12-13T10:00:00Z", **extra) -> dict:
	return {"tag_name": tag, "published_at": published, "draft": False, "prerelease": False, **extra}


class FakeReleases:
	"""Answers GET /repos/stablyai/orca/releases with `releases` (newest first, as GitHub does), or `status`."""

	def __init__(self, releases: list[dict], status: int = 200):
		self.releases, self.status, self.urls = releases, status, []

	def transport(self, method, url, headers, body):
		self.urls.append(url)
		assert (method, url) == ("GET", "https://api.github.com/repos/stablyai/orca/releases?per_page=100"), url
		return self.status, {}, json.dumps(self.releases if self.status == 200 else {"message": "boom"}).encode()

	def client(self) -> github.Client:
		return github.Client(token=lambda: "t", transport=self.transport)


def factory_repo() -> TempRepo:
	"""The factory's own repo: the only one the watch is for."""
	repo = TempRepo()
	(repo.root / "engine").mkdir()
	(repo.root / "install.sh").touch()
	return repo


class Case(unittest.TestCase):
	def mark(self, name: str, text: str, encoding: str = "utf-8") -> None:
		(self.ctx.state_dir / name).write_bytes(text.encode(encoding))

	def news(self, *releases: dict, status: int = 200) -> int:
		return has_orca_news.run(self.ctx, FakeReleases(list(releases), status).client(), [], NOW)


class OrcaReleasesTest(Case):
	@classmethod
	def setUpClass(cls):
		cls.repo = factory_repo()
		cls.addClassCleanup(cls.repo.close)
		cls.ctx = cls.repo.ctx()

	def setUp(self):
		(self.repo.root / "install.sh").touch()
		(self.ctx.state_dir / "orca-last-version").unlink(missing_ok=True)

	def test_no_mark_a_release_in_the_last_4_weeks_is_news(self):
		self.assertEqual(0, self.news(release("v1.4.310", "2026-11-20T10:00:00Z")))

	def test_no_mark_nothing_in_the_last_4_weeks_is_quiet(self):
		self.assertEqual(1, self.news(release("v1.4.200", "2026-11-01T10:00:00Z")))

	def test_the_mark_at_the_newest_release_is_quiet(self):
		self.mark("orca-last-version", "v1.4.310\n")
		self.assertEqual(1, self.news(release("v1.4.310"), release("v1.4.309")))

	def test_a_release_newer_than_the_mark_is_news(self):
		self.mark("orca-last-version", "v1.4.309")
		self.assertEqual(0, self.news(release("v1.4.310"), release("v1.4.309")))

	def test_versions_compare_as_numbers_not_text(self):
		self.mark("orca-last-version", "v1.4.99")
		self.assertEqual(0, self.news(release("v1.4.100")))
		self.mark("orca-last-version", "v1.4.100")
		self.assertEqual(1, self.news(release("v1.4.99")))

	def test_only_desktop_tags_count(self):
		self.mark("orca-last-version", "v1.4.310")
		self.assertEqual(1, self.news(release("android-v0.0.99", prerelease=True), release("v1.4.310")))
		self.assertEqual(1, self.news(release("v1.4.311-rc.1"), release("v1.4.310")))

	def test_a_draft_is_not_a_release(self):
		self.mark("orca-last-version", "v1.4.310")
		self.assertEqual(1, self.news(release("v1.4.311", published=None, draft=True)))

	def test_a_mark_written_by_powershell_5_is_read(self):
		"""PowerShell 5's `>` writes UTF-16 with a BOM"""
		self.mark("orca-last-version", "﻿v1.4.310\r\n", "utf-16-le")
		self.assertEqual(1, self.news(release("v1.4.310")))

	def test_a_failed_api_call_raises_never_reports_news(self):
		with self.assertRaises(github.ApiError):
			self.news(status=502)

	def test_a_mark_that_is_not_a_version_raises(self):
		for text in ("1.4.310", "v1.4.310 (2026-12-14)"):
			self.mark("orca-last-version", text)
			with self.assertRaises(ValueError):
				self.news(release("v1.4.310"))

	def test_another_project_always_runs_the_weekly_review(self):
		(self.ctx.repo_root / "install.sh").unlink()
		self.assertEqual(0, self.news(status=502))

	def test_arguments_are_refused(self):
		with self.assertRaises(Usage):
			has_orca_news.run(self.ctx, FakeReleases([]).client(), ["x"], NOW)


class UpstreamTest(Case):
	"""Orca is quiet in every test here, so the exit code is the upstream check's."""

	def setUp(self):
		self.repo = factory_repo()
		self.addCleanup(self.repo.close)
		self.ctx = self.repo.ctx()
		self.mark("orca-last-version", "v1.4.310")
		self.repo.publish()

	def add_upstream(self) -> None:
		upstream = self.repo.tmp / "upstream.git"
		subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(upstream)], check=True)
		self.repo.git("remote", "add", "upstream", upstream.as_posix())
		self.repo.git("push", "-q", "upstream", "main")

	def upstream_commit(self) -> str:
		"""A commit on upstream's main that origin's main lacks; returns its sha."""
		self.repo.git("switch", "-qc", "side")
		self.repo.git("commit", "-q", "--allow-empty", "-m", "upstream work")
		sha = self.repo.git("rev-parse", "HEAD").strip()
		self.repo.git("push", "-q", "upstream", "side:main")
		self.repo.git("update-ref", "-d", "refs/remotes/upstream/main")  # only the precheck's fetch brings it back
		self.repo.git("switch", "-q", "main")
		return sha

	def quiet(self) -> int:
		return self.news(release("v1.4.310"))

	def test_no_upstream_remote_is_quiet(self):
		self.assertEqual(1, self.quiet())

	def test_upstream_equal_to_origin_is_quiet(self):
		self.add_upstream()
		self.assertEqual(1, self.quiet())

	def test_upstream_ahead_of_origin_is_news(self):
		self.add_upstream()
		self.upstream_commit()
		self.assertEqual(0, self.quiet())

	def test_upstream_already_checked_is_quiet(self):
		self.add_upstream()
		self.mark("upstream-last-sha", self.upstream_commit() + "\n")
		self.assertEqual(1, self.quiet())

	def test_upstream_merged_into_origin_is_quiet(self):
		self.add_upstream()
		self.upstream_commit()
		self.repo.git("push", "-q", "origin", "side:main")
		self.assertEqual(1, self.quiet())

	def test_a_tag_with_the_base_s_name_hides_no_news(self):
		"""#278: `git fetch upstream main` takes the tag, and the branch it reads after that stays an older one."""
		self.add_upstream()
		self.upstream_commit()
		self.repo.git("push", "-q", "upstream", "main:refs/tags/main")
		self.repo.git("update-ref", "refs/remotes/upstream/main", "refs/heads/main")  # as the last fetch left it
		self.assertEqual(0, self.quiet())

	def test_a_missing_origin_base_raises_never_reports_news(self):
		self.add_upstream()
		self.upstream_commit()
		self.repo.git("update-ref", "-d", "refs/remotes/origin/main")
		with self.assertRaises(host.GitError):
			self.quiet()

	def test_a_stalled_upstream_times_out_on_time(self):
		"""A remote that accepts and never answers: the fetch must stop at its timeout, not when the remote lets go (#88)."""
		server = socket.socket()
		server.bind(("127.0.0.1", 0))
		server.listen()
		held, stop = [], threading.Event()

		def hold() -> None:
			server.settimeout(0.2)
			deadline = time.monotonic() + 20  # then let go, so a regression fails slowly instead of hanging
			while not stop.is_set() and time.monotonic() < deadline:
				try:
					held.append(server.accept()[0])
				except OSError:
					pass
			for c in held:
				c.close()
			server.close()

		thread = threading.Thread(target=hold, daemon=True)
		thread.start()
		self.repo.git("remote", "add", "upstream", f"http://127.0.0.1:{server.getsockname()[1]}/x.git")
		timeout, has_orca_news.FETCH_TIMEOUT = has_orca_news.FETCH_TIMEOUT, 2
		try:
			start = time.monotonic()
			with self.assertRaises(subprocess.TimeoutExpired):
				self.quiet()
			self.assertLess(time.monotonic() - start, 8)
		finally:
			has_orca_news.FETCH_TIMEOUT = timeout
			stop.set()
			thread.join()
			for _ in range(50):  # git's orphaned https helper keeps the repo open until it sees the socket close
				try:
					self.repo.close()
					break
				except PermissionError:
					time.sleep(0.1)


if __name__ == "__main__":
	unittest.main()
