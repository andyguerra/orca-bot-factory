"""verify.sh's item step over a stand-in `orca`: outside a bot's chat it is skipped, any other failure fails it (#263).
Run by verify.sh."""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
START = "Only a bot writes items, from one of its own chats. Run this from the bot's chat"


class ItemStepTest(unittest.TestCase):
	def item(self, message: str) -> subprocess.CompletedProcess:
		"""The item step's run when `orca` refuses every call with `message`."""
		with tempfile.TemporaryDirectory() as tmp:
			orca = Path(tmp, "orca")
			orca.write_text(f'#!/bin/sh\necho "{message}" >&2\nexit 1\n', encoding="utf-8", newline="\n")
			orca.chmod(0o755)
			env = {**os.environ, "ORCA": orca.as_posix(), "FACTORY_VERIFY_HOME": Path(tmp, "home").as_posix()}
			# which: on Windows a bare "bash" starts WSL's, in System32
			return subprocess.run([shutil.which("bash"), str(ROOT / ".claude/skills/verify/verify.sh"), "item"], env=env,
				capture_output=True, text=True, encoding="utf-8")

	def test_both_of_orcas_refusals_outside_a_bots_chat_skip_the_step(self):
		for message in (f"{START}.", f"{START}; your owner changes items in Orca."):
			with self.subTest(message):
				r = self.item(message)
				self.assertIn(f"skip item (not inside a bot's chat: {message})", r.stdout)
				self.assertEqual(0, r.returncode, r.stdout)

	def test_any_other_failure_fails_the_step_and_names_the_log(self):
		r = self.item("Orca is not running.")
		self.assertRegex(r.stdout, r"FAIL item: orca bot item add failed \(see \S+/item\.log\)")
		self.assertEqual(1, r.returncode, r.stdout)


if __name__ == "__main__":
	unittest.main()
