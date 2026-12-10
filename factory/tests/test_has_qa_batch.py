"""has-qa-batch (the QA batch precheck) over the GitHub fake: the `qa:batch` queue is ready when it holds
FACTORY_QA_BATCH_SIZE changes or its oldest has waited FACTORY_QA_BATCH_MAX_DAYS days. The script had no test; the age is
now worked out in Python, where the script's BSD-only `date -j` failed on Windows and Linux."""
from __future__ import annotations

import contextlib
import dataclasses
import io
import unittest
from datetime import datetime, timezone

from factory.config import Config
from factory.errors import Usage
from fakegithub import Rig
from line import has_qa_batch

NOW = datetime(2023, 11, 14, 12, 0, tzinfo=timezone.utc)


class HasQaBatchTest(unittest.TestCase):
	@classmethod
	def setUpClass(cls):
		cls.rig = Rig()

	@classmethod
	def tearDownClass(cls):
		cls.rig.close()

	def setUp(self):
		self.rig.reset()
		self.gh = self.rig.gh

	def queued(self, n: int, waited: str, title: str = "", merged: bool = False, state: str = "open") -> None:
		"""A `qa:batch` change that was opened (or, when merged, merged) at `waited`."""
		if merged:
			self.gh.add_pr(number=n, title=title, labels=["qa:batch"], state="closed", merged_at=waited)
			self.gh.items[n]["created_at"] = "2023-01-01T00:00:00Z"
		else:
			self.gh.add_pr(number=n, title=title, labels=["qa:batch"], state=state)
			self.gh.items[n]["created_at"] = waited

	def check(self, cfg: dict | None = None) -> tuple[int, str]:
		ctx = dataclasses.replace(self.rig.ctx, cfg=Config(cfg, {})) if cfg is not None else self.rig.ctx
		out = io.StringIO()
		with contextlib.redirect_stdout(out):
			rc = has_qa_batch.run(ctx, self.rig.tracker, self.rig.forge, [], NOW)
		return rc, out.getvalue()

	def test_an_empty_queue_is_not_the_time(self):
		self.assertEqual((1, ""), self.check())

	def test_a_full_queue_is_the_time_and_prints_the_list_oldest_first(self):
		for n in range(1, 6):
			self.queued(n, f"2023-11-1{n}T00:00:00Z", f"Tweak {n}")
		rc, out = self.check()
		self.assertEqual(0, rc)
		self.assertEqual("#1 Tweak 1\n#2 Tweak 2\n#3 Tweak 3\n#4 Tweak 4\n#5 Tweak 5\n", out)

	def test_a_short_young_queue_waits(self):
		for n in range(1, 5):
			self.queued(n, "2023-11-13T00:00:00Z")
		self.assertEqual((1, ""), self.check())

	def test_a_short_queue_whose_oldest_waited_three_days_is_the_time(self):
		self.queued(1, "2023-11-11T11:59:00Z", "Old tweak")
		self.queued(2, "2023-11-14T00:00:00Z", "New tweak")
		self.assertEqual((0, "#1 Old tweak\n#2 New tweak\n"), self.check())

	def test_a_short_queue_whose_oldest_waited_under_three_days_waits(self):
		self.queued(1, "2023-11-11T12:01:00Z")
		self.assertEqual(1, self.check()[0])

	def test_a_merged_change_waits_from_its_merge_not_from_its_creation(self):
		self.queued(1, "2023-11-14T00:00:00Z", merged=True)
		self.assertEqual(1, self.check()[0])
		self.queued(2, "2023-11-01T00:00:00Z", merged=True)
		self.assertEqual(0, self.check()[0])

	def test_a_closed_change_that_never_merged_is_not_queued(self):
		self.queued(1, "2023-10-01T00:00:00Z", state="closed")
		self.assertEqual((1, ""), self.check())

	def test_the_size_and_the_days_come_from_the_config(self):
		for n in (1, 2):
			self.queued(n, "2023-11-13T00:00:00Z")
		self.assertEqual(1, self.check()[0])
		self.assertEqual(0, self.check({"FACTORY_QA_BATCH_SIZE": "2"})[0])
		self.queued(3, "2023-11-10T00:00:00Z")
		self.assertEqual(1, self.check({"FACTORY_QA_BATCH_SIZE": "9", "FACTORY_QA_BATCH_MAX_DAYS": "5"})[0])
		self.assertEqual(0, self.check({"FACTORY_QA_BATCH_SIZE": "9", "FACTORY_QA_BATCH_MAX_DAYS": "4"})[0])

	def test_changes_without_the_label_are_not_queued(self):
		self.gh.add_pr(number=1, labels=["factory:qa"])
		self.assertEqual((1, ""), self.check())

	def test_arguments_are_a_usage_error(self):
		with self.assertRaises(Usage):
			has_qa_batch.run(self.rig.ctx, self.rig.tracker, self.rig.forge, ["x"])


if __name__ == "__main__":
	unittest.main()
