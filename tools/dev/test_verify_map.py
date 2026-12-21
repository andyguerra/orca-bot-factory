"""The verification map's station table agrees with the station table: the map names exactly the stations of
lines/dev/stations.tsv, and each station's Precheck cell is its precheck's command, not its arguments
(`factory has-work opus` -> `has-work`, a factory/bin script `has-x.sh now` -> `has-x.sh`, `-` -> `-`). Run by verify.sh."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCHEDULER = "the scheduler (Nhịp)"  # the map's one row that is not a station


def command(precheck: list[str]) -> str:
	"""The precheck's command, read the way engine/py/factory/stations.py reads the cell."""
	if precheck in ([], ["-"]):
		return "-"
	if precheck[0] == "factory":
		return precheck[1] if len(precheck) > 1 else ""
	return precheck[0]


def stations() -> dict[str, str]:
	"""station key -> precheck command, from the stations.tsv rows (short rows padded, as stations.py does)."""
	out = {}
	for line in (ROOT / "lines/dev/stations.tsv").read_text(encoding="utf-8").splitlines():
		if line.startswith("#") or not line.strip():
			continue
		cells = line.split("\t") + [""] * 10
		out[cells[0]] = command(cells[7].split())
	return out


def mapped() -> dict[str, str]:
	"""station key -> Precheck cell, from the map's station-steps table (a row may name several stations)."""
	text = (ROOT / ".claude/skills/verify/features/README.md").read_text(encoding="utf-8")
	table = text.split("## Station steps", 1)[1]
	out = {}
	for row in re.findall(r"^\|(.+)\|$", table, re.M):
		cells = [c.strip() for c in row.split("|")]
		if len(cells) >= 2 and cells[0] not in ("Station (stations.tsv)", "---"):
			for key in cells[0].split(", "):
				out[key] = cells[1].strip("`")
	return out


class VerifyMapTest(unittest.TestCase):
	def test_every_station_precheck_matches_the_map(self):
		real, shown = stations(), mapped()
		for key, precheck in real.items():
			with self.subTest(key):
				self.assertIn(key, shown, f"station {key} is not in the verification map")
				self.assertEqual(precheck, shown[key], f"station {key}: stations.tsv says {precheck!r}, the map says {shown[key]!r}")

	def test_the_map_names_no_station_that_is_gone(self):
		gone = sorted(set(mapped()) - set(stations()) - {SCHEDULER})
		self.assertEqual(gone, [], f"the verification map names stations not in stations.tsv: {', '.join(gone)}")


if __name__ == "__main__":
	unittest.main()
