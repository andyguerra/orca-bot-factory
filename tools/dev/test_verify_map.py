"""The verification map's station table agrees with the station table: each station's Precheck cell is the command of its
`precheck` in lines/dev/stations.tsv (`factory has-work opus` -> `has-work`, `-` -> `-`). Run by verify.sh."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def stations() -> dict[str, str]:
	"""station key -> precheck command, from the stations.tsv rows."""
	out = {}
	for line in (ROOT / "lines/dev/stations.tsv").read_text(encoding="utf-8").splitlines():
		if line.startswith("#") or not line.strip():
			continue
		cells = line.split("\t")
		words = cells[7].split()
		out[cells[0]] = "-" if words == ["-"] else words[1]  # "factory <command> [args]"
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


if __name__ == "__main__":
	unittest.main()
