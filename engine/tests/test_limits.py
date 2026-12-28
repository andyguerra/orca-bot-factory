"""Model limits (`factory limited`)."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from factory import limits

NOW = 1_800_000_000.0
PROBE = 60  # FACTORY_CODEX_PROBE_MIN


def iso(t: float) -> str:
	return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class CodexTest(unittest.TestCase):
	def check(self, *records: dict) -> bool:
		with tempfile.TemporaryDirectory() as d:
			if records:
				f = Path(d) / "2026" / "11" / "rollout.jsonl"
				f.parent.mkdir(parents=True)
				f.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
			return limits.codex_limited(PROBE, d, NOW)[0]

	def rec(self, ago: float, **rate_limits) -> dict:
		return {"timestamp": iso(NOW - ago), "payload": {"rate_limits": rate_limits}}

	def test_no_records_means_usable(self):
		self.assertFalse(self.check())

	def test_a_full_window_is_out_until_it_resets(self):
		self.assertTrue(self.check(self.rec(60, primary={"used_percent": 100, "resets_at": NOW + 3600})))
		self.assertTrue(self.check(self.rec(60, secondary={"used_percent": 99.5, "resets_in_seconds": 7200})))
		self.assertFalse(self.check(self.rec(60, primary={"used_percent": 100, "resets_at": NOW - 10})))
		self.assertFalse(self.check(self.rec(60, primary={"used_percent": 40, "resets_at": NOW + 3600})))

	def test_out_of_credit_rests_then_gets_one_retry(self):
		self.assertTrue(self.check(self.rec(10 * 60, rate_limit_reached_type="credits")))
		self.assertFalse(self.check(self.rec(70 * 60, rate_limit_reached_type="credits")))

	def test_newest_record_decides(self):
		self.assertFalse(self.check(self.rec(7200, primary={"used_percent": 100, "resets_at": NOW + 3600}),
			self.rec(60, primary={"used_percent": 10, "resets_at": NOW + 3600})))


class FableTest(unittest.TestCase):
	def check(self, text: str, resets: float | None, ago: float = 60) -> bool:
		with tempfile.TemporaryDirectory() as d:
			f = Path(d) / "project-a" / "session.jsonl"
			f.parent.mkdir()
			info = {"status": "rejected", **({"resetsAt": resets} if resets else {})}
			f.write_text(json.dumps({"timestamp": iso(NOW - ago), "message": text, "rate_limit_info": info}) + "\n", encoding="utf-8")
			os.utime(f, (NOW - ago, NOW - ago))
			return limits.fable_limited(PROBE, d, NOW)[0]

	def test_reset_time_in_the_future(self):
		self.assertTrue(self.check("You've hit your Fable limit", NOW + 3600))
		self.assertTrue(self.check("You've hit your limit", NOW + 3600))
		self.assertFalse(self.check("You've hit your Fable limit", NOW - 10))

	def test_no_reset_time_rests_for_the_probe_then_retries(self):
		self.assertTrue(self.check("You've hit your Fable limit", None, ago=10 * 60))
		self.assertFalse(self.check("You've hit your Fable limit", None, ago=70 * 60))

	def test_other_rejections_do_not_count(self):
		self.assertFalse(self.check("Some other model's limit", NOW + 3600))

	def test_no_sessions_means_usable(self):
		with tempfile.TemporaryDirectory() as d:
			self.assertFalse(limits.fable_limited(PROBE, d, NOW)[0])


if __name__ == "__main__":
	unittest.main()
