"""mouse claim|release|status (the exclusive real mouse for QA) over the GitHub fake. Ported from the old mouse-test.sh;
each test names its check. The overlapping runs are threads in one process, all racing for the one lock folder."""
from __future__ import annotations

import contextlib
import io
import os
import threading
import unittest
from unittest import mock

from factory import host
from factory.errors import Die, Usage
from fakegithub import Rig
from line import mouse


class MouseCase(unittest.TestCase):
	@classmethod
	def setUpClass(cls):
		cls.rig = Rig()

	@classmethod
	def tearDownClass(cls):
		cls.rig.close()

	def setUp(self):
		host.remove_tree(mouse.lock_dir(self.rig.ctx))  # the fake's reset only clears lock files, and this lock is a folder
		self.rig.reset()
		self.gh = self.rig.gh

	def pr(self, n: int, *labels: str) -> None:
		self.gh.add_pr(number=n, labels=list(labels))

	def run_mouse(self, *args: str) -> tuple[int, str]:
		"""(exit code, Die message) of `factory mouse ...`, printing to the current stdout; a Die is exit 1."""
		try:
			return mouse.run(self.rig.ctx, self.rig.tracker, self.rig.forge, list(args)), ""
		except Die as e:
			return 1, str(e)

	def mouse(self, *args: str):
		"""(exit code, stdout, stderr message) of `factory mouse ...`; a Die is exit 1 with its message."""
		out = io.StringIO()
		with contextlib.redirect_stdout(out):
			rc, err = self.run_mouse(*args)
		return rc, out.getvalue(), err

	def claim(self, n: int) -> int:
		return self.mouse("claim", str(n))[0]

	def held(self) -> bool:
		return mouse.lock_dir(self.rig.ctx).is_dir()

	def lent(self, n: int) -> bool:
		return "qa:mouse-ok" in self.gh.labels(n)

	def results(self, result: str) -> list[dict]:
		return [r for r in self.rig.runs() if r["result"] == result]


class LockTest(MouseCase):
	def fixture(self) -> None:
		self.pr(1, "factory:review", "qa:mouse-ok")
		self.pr(5, "factory:needs-human", "qa:needs-mouse", "qa:mouse-ok")

	def test_a_PR_still_in_review_cannot_borrow_the_mouse(self):
		"""a PR still in review cannot borrow the mouse"""
		self.fixture()
		self.assertEqual(1, self.claim(1))

	def test_and_the_label_stays(self):
		"""...and the label stays (a PR still in review cannot borrow the mouse)"""
		self.fixture()
		self.claim(1)
		self.assertTrue(self.lent(1))

	def overlapping(self, n: int) -> list[int]:
		codes: list[int] = []
		errors: list[Exception] = []
		start = threading.Barrier(4)

		def one():
			start.wait()
			try:
				codes.append(self.run_mouse("claim", str(n))[0])
			except Exception as e:
				errors.append(e)
		threads = [threading.Thread(target=one) for _ in range(4)]
		# One redirect for all four threads: redirect_stdout swaps the process-wide sys.stdout, so threads that each
		# redirect and finish out of order leave a StringIO behind.
		with contextlib.redirect_stdout(io.StringIO()):
			for t in threads:
				t.start()
			for t in threads:
				t.join(60)
		self.assertEqual([], errors)
		self.assertFalse(any(t.is_alive() for t in threads), "a claim is still running after 60 s")
		self.assertEqual(4, len(codes))
		return codes

	def test_four_overlapping_QA_runs_exactly_one_gets_the_mouse(self):
		"""four overlapping QA runs: exactly one gets the mouse"""
		self.fixture()
		self.assertEqual(1, self.overlapping(5).count(0))

	def test_the_approval_label_is_removed(self):
		"""the approval label is removed"""
		self.fixture()
		self.claim(5)
		self.assertFalse(self.lent(5))

	def test_another_PR_cannot_release_the_lock(self):
		"""another PR cannot release the lock"""
		self.fixture()
		self.claim(5)
		rc, _, why = self.mouse("release", "1")
		self.assertEqual(1, rc)
		self.assertIn("belongs to pr#5", why)
		self.assertTrue(self.held())

	def test_release_the_lock(self):
		"""release the lock"""
		self.fixture()
		self.claim(5)
		self.assertEqual(0, self.mouse("release", "5")[0])
		self.assertFalse(self.held())

	def test_an_approval_is_used_once(self):
		"""an approval is used once"""
		self.fixture()
		self.claim(5)
		self.mouse("release", "5")
		self.assertEqual(1, self.claim(5))


class ConfirmedRemovalTest(MouseCase):
	"""The mouse only after the forge confirms the flag removal; every failure releases the lock and leaves the flag."""

	def failing_claim(self, how: str) -> int:
		self.pr(7, "factory:qa", "qa:mouse-ok")
		if how == "read":
			self.gh.fail("GET", "pulls/7")
		elif how == "delete":
			self.gh.fail("DELETE", "labels")
		elif how == "race":  # the owner withdraws the label right after the read, before the removal
			real = self.rig.forge.get

			def read_then_withdraw(id):
				change = real(id)
				self.gh.items[7]["labels"].remove("qa:mouse-ok")
				return change
			with mock.patch.object(self.rig.forge, "get", side_effect=read_then_withdraw):
				return self.claim(7)
		return self.claim(7)

	def test_read_error_while_removing_the_label_claim_fails(self):
		"""read error while removing the label: claim fails"""
		self.assertEqual(1, self.failing_claim("read"))

	def test_read_error_releases_the_lock(self):
		"""...and releases the lock (read error)"""
		self.failing_claim("read")
		self.assertFalse(self.held())

	def test_delete_error_while_removing_the_label_claim_fails(self):
		"""delete error while removing the label: claim fails"""
		self.assertEqual(1, self.failing_claim("delete"))

	def test_delete_error_releases_the_lock(self):
		"""...and releases the lock (delete error)"""
		self.failing_claim("delete")
		self.assertFalse(self.held())

	def test_the_approval_label_stays_for_a_later_run(self):
		"""...the approval label stays for a later run (after a read error and a delete error)"""
		self.failing_claim("read")
		self.assertTrue(self.lent(7))
		self.rig.reset()
		self.failing_claim("delete")
		self.assertTrue(self.lent(7))

	def test_label_withdrawn_mid_claim_claim_fails(self):
		"""label withdrawn mid-claim: claim fails"""
		self.assertEqual(1, self.failing_claim("race"))

	def test_label_withdrawn_mid_claim_releases_the_lock(self):
		"""...and releases the lock (label withdrawn mid-claim)"""
		self.failing_claim("race")
		self.assertFalse(self.held())


class LongRunTest(MouseCase):
	"""The lock never expires by itself: a long QA run keeps the mouse, the next run waits."""

	def fixture(self) -> None:
		self.pr(7, "factory:qa", "qa:mouse-ok")
		self.pr(8, "factory:qa", "qa:mouse-ok")
		self.claim(7)

	def test_the_first_run_gets_the_mouse_for_PR_7(self):
		"""the first run gets the mouse for PR 7"""
		self.fixture()
		self.assertTrue(self.held())

	def test_the_running_runs_old_lock_still_blocks_the_PR_8_run(self):
		"""the running run's old lock still blocks the PR 8 run"""
		self.fixture()
		os.utime(mouse.lock_dir(self.rig.ctx), (1_577_836_800, 1_577_836_800))  # 2020-01-01
		self.assertEqual(1, self.claim(8))

	def test_PR_8_keeps_its_approval_label(self):
		"""...PR 8 keeps its approval label"""
		self.fixture()
		self.claim(8)
		self.assertTrue(self.lent(8))

	def test_status_says_who_holds_it(self):
		"""status says who holds it"""
		self.fixture()
		self.assertEqual("held: pr#7", " ".join(self.mouse("status")[1].split()[:2]))

	def test_release_by_hand_as_suggested(self):
		"""release by hand as suggested (pr#7)"""
		self.fixture()
		_, _, why = self.mouse("claim", "8")
		self.assertIn("factory mouse release pr#7", why)
		self.mouse("release", "pr#7")
		self.assertFalse(self.held())

	def test_once_the_earlier_run_ends_PR_8_gets_it(self):
		"""once the earlier run ends PR 8 gets it"""
		self.fixture()
		self.mouse("release", "pr#7")
		self.assertEqual(0, self.claim(8))


class MouseTest(MouseCase):
	def test_a_claim_prints_the_mouse_and_writes_the_owner_into_the_lock_folder(self):
		self.pr(7, "factory:qa", "qa:mouse-ok")
		rc, out, _ = self.mouse("claim", "7")
		self.assertEqual((0, "MOUSE=pr#7\n"), (rc, out))
		self.assertTrue(mouse.lock_dir(self.rig.ctx).joinpath("owner").read_text(encoding="utf-8").startswith("pr#7 20"))
		(line,) = self.results("claimed")
		self.assertEqual(("qa-mouse", "pr#7", "qa"), (line["station"], line["ref"], line["role"]))

	def test_the_run_log_has_a_released_line(self):
		self.pr(7, "factory:qa", "qa:mouse-ok")
		self.claim(7)
		self.mouse("release", "7")
		(line,) = self.results("released")
		self.assertEqual("pr#7", line["ref"])

	def test_a_needs_human_PR_with_the_needs_mouse_mark_is_lent_the_mouse(self):
		self.pr(5, "factory:needs-human", "qa:needs-mouse", "qa:mouse-ok")
		self.assertEqual(0, self.claim(5))

	def test_a_needs_human_PR_without_the_mark_is_not(self):
		self.pr(5, "factory:needs-human", "qa:mouse-ok")
		self.assertEqual(1, self.claim(5))
		self.assertTrue(self.lent(5))

	def test_a_PR_at_qa_without_the_label_is_not_lent_the_mouse(self):
		self.pr(5, "factory:qa")
		rc, _, why = self.mouse("claim", "5")
		self.assertEqual(1, rc)
		self.assertIn("no mouse loan", why)
		self.assertFalse(self.held())

	def test_a_merged_PR_is_not_lent_the_mouse(self):
		n = self.gh.add_pr(number=5, labels=["factory:qa", "qa:mouse-ok"], state="closed", merged_at="2026-01-01T00:00:00Z")
		self.assertEqual(1, self.claim(n))

	def test_a_PR_that_does_not_exist_is_not_lent_the_mouse(self):
		self.assertEqual(1, self.claim(99))
		self.assertFalse(self.held())

	def test_the_lock_is_a_folder_made_with_mkdir(self):
		"""a lock folder somebody else made blocks the claim, whatever it holds"""
		self.pr(7, "factory:qa", "qa:mouse-ok")
		mouse.lock_dir(self.rig.ctx).mkdir()
		rc, _, why = self.mouse("claim", "7")
		self.assertEqual(1, rc)
		self.assertIn("another run holds the mouse (?)", why)
		self.assertTrue(self.lent(7))

	def test_status_of_a_free_mouse(self):
		self.assertEqual((0, "free\n"), self.mouse("status")[:2])

	def test_release_of_a_free_mouse_is_fine(self):
		self.assertEqual(0, self.mouse("release", "7")[0])
		self.assertEqual([], self.results("released"))

	def test_a_wrong_command_line(self):
		for args in ([], ["claim", "1", "2"]):
			with self.assertRaises(Usage):
				mouse.run(self.rig.ctx, self.rig.tracker, self.rig.forge, args)
		self.assertEqual(1, self.mouse("claim")[0])
		self.assertEqual(1, self.mouse("release")[0])
		self.assertEqual(1, self.mouse("borrow", "1")[0])


if __name__ == "__main__":
	unittest.main()
