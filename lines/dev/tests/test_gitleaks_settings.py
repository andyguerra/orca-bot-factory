"""The gate's copy of gitleaks' settings skips no file by its name alone (GHSA-6mwg-55mf-873w, #262). The file is replaced by hand
at each gitleaks update, and upstream's own copy brings such skips back. Reads the text itself: Python 3.9 has no TOML reader."""
from __future__ import annotations

import re
import unittest

from line import gate

HEADER = re.compile(r"\s*\[\[?\s*([\w.]+)\s*\]\]?\s*(?:#.*)?$")
KEY = re.compile(r"""\s*(["']?)([\w.]+)\1\s*=""")
FIX = ("a file would be skipped for its name alone. In {file}, remove the `paths` of each block named here, or, in a rule, "
	"narrow it with `condition = \"AND\"` and a regex")


def name_skips(text: str) -> list[str]:
	"""The allowlist blocks that skip files by name alone: a global one with `paths`, or a rule's with `paths` but not both
	`condition = "AND"` and a regex. An allowlist written as a value (`allowlists = [{...}]`) is named too: it is not read."""
	bad: list[str] = []
	table, rule = "", ""
	keys: dict[str, str] = {}
	key = ""

	def close() -> None:
		if table in ("allowlist", "allowlists") and "paths" in keys:
			bad.append(f"the global [{table}]")
		if table in ("rules.allowlist", "rules.allowlists") and "paths" in keys \
				and not (re.search(r"""=\s*["']AND["']""", keys.get("condition", "")) and re.search("[\"']", keys.get("regexes", ""))):
			bad.append(f"an allowlist of rule {rule}")

	for line in text.splitlines():
		if header := HEADER.match(line):
			close()
			table, keys, key = header[1], {}, ""
		elif found := KEY.match(line):
			key = found[2]
			keys[key] = line
			if table == "rules" and key == "id":
				rule = line.split("=", 1)[1].strip().strip("\"'")
			if "allowlist" in key:
				bad.append(f"`{key}` in [{table}]")
		elif key and not line.lstrip().startswith("#"):
			keys[key] += line
	close()
	return bad


class SettingsTest(unittest.TestCase):
	def setUp(self):
		self.text = gate.GITLEAKS_DEFAULTS.read_text(encoding="utf-8")

	def test_the_gates_settings_skip_no_file_by_name_alone(self):
		self.assertEqual([], name_skips(self.text), FIX.format(file=gate.GITLEAKS_DEFAULTS.name))

	def test_a_global_paths_list_is_named(self):
		copy = self.text.replace("[allowlist]\n", "[allowlist]\npaths = [\n    \'\'\'go\\.sum$\'\'\',\n]\n")
		self.assertEqual(["the global [allowlist]"], name_skips(copy))
		self.assertEqual(["the global [allowlists]"], name_skips(copy.replace("[allowlist]\n", "[[allowlists]]\n")))

	def test_a_rules_paths_need_AND_and_a_regex(self):
		paths, both, regex = "paths = [\'\'\'a$\'\'\']\n", 'condition = "AND"\n', "regexes = [\n    \'\'\'b\'\'\',\n]\n"
		for table in ("[[rules.allowlists]]", "[rules.allowlist]"):
			for body, bad in ((paths, True), (paths + both, True), (paths + regex, True), (paths + both + "regexes = []\n", True),
					(paths + both + regex, False), (regex, False)):
				with self.subTest(table=table, body=body):
					got = name_skips(f'{self.text}\n[[rules]]\nid = "new-rule"\n{table}\n{body}')
					self.assertEqual(["an allowlist of rule new-rule"] if bad else [], got)

	def test_an_allowlist_written_as_a_value_is_named(self):
		self.assertEqual(["`allowlists` in [rules]"], name_skips("[[rules]]\nallowlists = [{ paths = [\'\'\'a$\'\'\'] }]\n"))


if __name__ == "__main__":
	unittest.main()
