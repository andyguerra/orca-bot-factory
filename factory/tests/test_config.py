"""factory/config.sh is read without bash, so the reader must give what bash gives when it sources the file."""
from __future__ import annotations

import subprocess
import unittest

from factory import host
from factory.config import Config, ConfigError, parse
from factorytest import TempRepo


class ParseTest(unittest.TestCase):
	def test_value_forms(self):
		text = '''# comment
A="double $HOME_X ${MISSING:-fallback} ${SET:-unused}"   # trailing comment
B='single $HOME_X'
C=42          # a number
D="${D:-from file}"
'''
		got = parse(text, {"HOME_X": "/h", "SET": "yes", "D": "from env"})
		self.assertEqual({"A": "double /h fallback yes", "B": "single $HOME_X", "C": "42", "D": "from env"}, got)

	def test_file_wins_over_environment_and_unset_keys_fall_through(self):
		cfg = Config(parse('FACTORY_TZ="UTC"\n', {}), {"FACTORY_TZ": "Europe/Madrid", "ONLY_ENV": "e"})
		self.assertEqual("UTC", cfg.get("FACTORY_TZ"))
		self.assertEqual("e", cfg.get("ONLY_ENV"))
		self.assertEqual("d", cfg.get("NOWHERE", "d"))

	def test_rejects_what_it_cannot_read(self):
		for bad in ('A="open', "A=one two", "not a line", "A=$(date)", 'A="$(date)"', "A=`date`",
				'A="${B:=x}"', 'A=$((1+2))'):
			with self.subTest(bad=bad), self.assertRaises(ConfigError):
				parse(bad, {})


class SameAsBashTest(unittest.TestCase):
	def test_installed_config_sh(self):
		with TempRepo() as r:
			path = r.factory / "config.sh"
			ours = parse(path.read_text(encoding="utf-8"), {})
			script = 'set -e; . "$1"; shift; for k in "$@"; do printf "%s=%s\\n" "$k" "${!k}"; done'
			out = subprocess.run([host.find_bash(), "-c", script, "_", path.as_posix(), *ours], capture_output=True,
				text=True, encoding="utf-8", env={"PATH": "/usr/bin:/bin"})
			self.assertEqual(0, out.returncode, out.stderr)
			bash = dict(line.split("=", 1) for line in out.stdout.splitlines())
			self.assertEqual(bash, ours)
			self.assertGreater(len(ours), 20)


if __name__ == "__main__":
	unittest.main()
