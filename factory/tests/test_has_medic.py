"""has-medic (the Medic's precheck) over a run log and a tick error log in a temp install. The script had no test of its
own; the check of its error-log reading against what `factory tick` writes is HasMedicTest in test_tick.py."""
from __future__ import annotations

import unittest
from datetime import datetime, timezone

from factory import owed, runlog
from factory.errors import Usage
from fakegithub import Rig
from line import has_medic

T0 = datetime(2023, 11, 14, 10, 0, tzinfo=timezone.utc)
AFTER = datetime(2023, 11, 14, 11, 0, tzinfo=timezone.utc)
BEFORE = datetime(2023, 11, 14, 9, 0, tzinfo=timezone.utc)


class HasMedicTest(unittest.TestCase):
	@classmethod
	def setUpClass(cls):
		cls.rig = Rig()

	@classmethod
	def tearDownClass(cls):
		cls.rig.close()

	def setUp(self):
		self.rig.reset()
		self.state = self.rig.ctx.state_dir
		for name in ("medic-last", "nhip/error.log"):
			(self.state / name).unlink(missing_ok=True)

	def medic(self) -> int:
		return has_medic.run(self.rig.ctx, [])

	def log(self, station: str, result: str, at: datetime = AFTER) -> None:
		runlog.append(self.rig.ctx, station, "pr#1", result, now=at)

	def mark(self, at: str = "2023-11-14T10:00:00Z") -> None:
		(self.state / "medic-last").write_text(at + "\n", encoding="utf-8")

	def error_log(self, text: str) -> None:
		(self.state / "nhip").mkdir(exist_ok=True)
		(self.state / "nhip" / "error.log").write_text(text, encoding="utf-8")

	def test_a_quiet_factory_needs_no_medic(self):
		self.log("shipper", "merged")
		self.log("builder-opus", "claimed")
		self.assertEqual(1, self.medic())

	def test_a_blocked_merge_since_the_last_run_needs_the_medic(self):
		self.mark()
		self.log("shipper", "blocked:merge")
		self.assertEqual(0, self.medic())

	def test_any_shipper_block_counts(self):
		for result in ("blocked:gate-not-green", "blocked:head-changed", "blocked:unapproved-head"):
			self.rig.reset()
			self.log("shipper", result)
			self.assertEqual(0, self.medic(), result)

	def test_a_failed_release_needs_the_medic_and_a_good_one_does_not(self):
		self.log("release", "ok")
		self.assertEqual(1, self.medic())
		self.log("release", "fail")
		self.assertEqual(0, self.medic())

	def test_a_failed_script_station_or_a_lease_the_tick_released_needs_the_medic(self):
		for result in ("failed", "lease-ttl", "lease-unstarted", "lease-ended"):
			self.rig.reset()
			self.log("nhip", result)
			self.assertEqual(0, self.medic(), result)

	def test_other_Nhip_results_do_not(self):
		self.log("nhip", "lease-skipped")
		self.log("nhip", "dispatched")
		self.assertEqual(1, self.medic())

	def test_the_same_result_from_another_station_does_not(self):
		self.log("review", "blocked:merge")
		self.log("qa", "fail")
		self.log("shipper", "lease-ttl")
		self.log("review", "lease-lost")
		self.log("qa", "lease-lost")
		self.assertEqual(1, self.medic())

	def test_what_the_Medic_already_saw_does_not_count_again(self):
		"""has-medic: medic-last newer than the error -> exits 1"""
		self.log("shipper", "blocked:merge", BEFORE)
		self.mark()
		self.assertEqual(1, self.medic())

	def test_without_a_mark_everything_is_new(self):
		self.log("shipper", "blocked:merge", BEFORE)
		self.assertEqual(0, self.medic())

	def test_a_new_error_line_needs_the_medic(self):
		"""has-medic: error newer than medic-last -> exits 0"""
		self.mark()
		self.error_log("2023-11-14T10:30:00Z factory tick failed midway\n")
		self.assertEqual(0, self.medic())

	def test_an_old_error_line_does_not(self):
		self.mark()
		self.error_log("2023-11-14T09:30:00Z factory tick failed midway\n")
		self.assertEqual(1, self.medic())

	def test_the_alarm_for_an_owed_flag_does_not(self):
		self.error_log(f"2023-11-14T10:30:00Z alarm: {owed.ALARM} https://github.com/acme/app/pull/7 waits\n")
		self.assertEqual(1, self.medic())

	def test_a_line_without_a_time_never_counts(self):
		"""has-medic: a line without a time does not count"""
		self.error_log("Error: stray line without a time\n  at somewhere\n")
		self.assertEqual(1, self.medic())

	def test_a_missing_error_log_counts_for_nothing(self):
		self.log("shipper", "merged")
		self.assertEqual(1, self.medic())

	def test_a_damaged_run_log_line_is_skipped(self):
		self.log("shipper", "blocked:merge")
		with open(self.rig.ctx.runs, "a", encoding="utf-8") as f:
			f.write("not json\n")
		self.assertEqual(0, self.medic())

	def test_arguments_are_a_usage_error(self):
		with self.assertRaises(Usage):
			has_medic.run(self.rig.ctx, ["x"])


if __name__ == "__main__":
	unittest.main()
