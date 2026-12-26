"""The scheduler's heartbeat, <state>/nhip/awake: when a gap between two ticks counts as the computer having been off (#228)."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from factory import awake

T = 1_800_000_000


class AwakeTest(unittest.TestCase):
	def setUp(self):
		tmp = tempfile.TemporaryDirectory()
		self.addCleanup(tmp.cleanup)
		self.state = Path(tmp.name)
		self.file = self.state / "nhip" / "awake"
		self.file.parent.mkdir()
		self.failures: list[str] = []

	def beat(self, now: int) -> int:
		return awake.beat(self.state, now, self.failures.append)

	def test_the_first_heartbeat_is_no_return(self):
		self.assertEqual(0, awake.back(self.state, T))
		self.assertEqual(0, self.beat(T))
		self.assertEqual({"last": T, "back": 0}, json.loads(self.file.read_text(encoding="utf-8")))

	def test_fifteen_minutes_is_no_gap_and_one_second_more_is(self):
		self.beat(T)
		self.assertEqual(0, self.beat(T + 900))
		self.assertEqual(T + 1801, self.beat(T + 1801))

	def test_the_return_is_kept_until_the_next_gap(self):
		self.beat(T)
		first = self.beat(T + 5000)
		self.assertEqual([first, first], [self.beat(T + 5300), self.beat(T + 5600)])
		self.assertEqual(T + 9000, self.beat(T + 9000))

	def test_a_file_that_cannot_be_read_means_back_now(self):
		"""A power cut can leave it empty or half written; the mistake falls on the side of waiting."""
		for text in ("", "not json", "[]", "{}", '{"last": "x", "back": 0}', '{"last": 1e999, "back": 0}'):
			with self.subTest(text):
				self.file.write_text(text, encoding="utf-8")
				self.assertEqual(T, awake.back(self.state, T))
				self.assertEqual(T, self.beat(T))
				self.assertEqual(T, self.beat(T + 300))

	def test_a_heartbeat_from_a_clock_that_ran_ahead_means_back_now(self):
		self.beat(T - 300)
		self.beat(T + 86400)
		self.assertEqual(T, self.beat(T))
		self.assertEqual(T, self.beat(T + 300))

	def test_a_heartbeat_that_cannot_be_written_is_reported_and_still_answers(self):
		self.file.mkdir()
		self.assertEqual(T, self.beat(T))
		self.assertEqual(1, len(self.failures))
		self.assertIn("awake", self.failures[0])

	def test_a_reader_before_the_first_tick_after_the_return_gets_now(self):
		self.beat(T)
		self.assertEqual(0, awake.back(self.state, T + 900))
		self.assertEqual(T + 901, awake.back(self.state, T + 901))


if __name__ == "__main__":
	unittest.main()
