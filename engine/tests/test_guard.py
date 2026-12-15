"""`factory guard`, the PreToolUse hook in each station bot's home: it refuses a command that makes a workspace the wrong
way and allows everything else (#86)."""
from __future__ import annotations

import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from factory import guard, host, setup_bots

REFUSED = [
	"orca worktree create --repo path:D:/p --name helper",
	"cd D:/p && orca worktree create --name x --json",
	'& "C:\\Users\\a\\AppData\\Local\\Programs\\orca\\orca.exe" worktree create --name x',
	"git status; /usr/local/bin/orca worktree create --name x",
	"orca orchestration worker-start --worktree new-top-level --agent claude --spec 'read the code'",
	"orca orchestration worker-start --agent claude --worktree=new --spec x",
	"echo start\norca orchestration worker-start --repo path:D:/p --worktree new-top-level --agent claude --spec x",
	"$j = orca worktree create --name x --json | ConvertFrom-Json",
	"orca orchestration worker-start --agent claude --spec 'Read X; report back' --worktree new-top-level",
	"orca worktree list --json; orca worktree create --name x",
]

ALLOWED = [
	"orca orchestration worker-start --worktree new-child --agent claude --spec 'build it'",
	"orca orchestration worker-start --worktree new-child --repo path:D:/p --agent claude --spec x",
	"orca orchestration worker-start --worktree current --agent claude --spec x",
	"orca orchestration worker-start --task t1 --agent claude",
	"D:/p/factory/bin/factory.cmd start builder-opus build-opus:1",
	"orca worktree list --json",
	"orca worktree rm --worktree path:D:/x --force",
	"grep -rn 'orca worktree create' engine/",
	'git commit -m "Refuse orca worktree create and worker-start --worktree new-top-level"',
	"gh issue comment 86 --body 'the hook refuses orca worktree create'",
	"gh issue comment 86 --body='orca worktree create is refused'",
	"ls -la",
]


def call(command, tool: str = "Bash") -> tuple[int, str]:
	err = io.StringIO()
	rc = guard.run(io.StringIO(json.dumps({"tool_name": tool, "tool_input": {"command": command}})), err)
	return rc, err.getvalue()


class GuardTest(unittest.TestCase):
	def test_refuses_a_command_that_makes_a_workspace_the_wrong_way(self):
		for command in REFUSED:
			with self.subTest(command=command):
				self.assertEqual(guard.REFUSED, call(command)[0])

	def test_the_refusal_names_both_right_routes(self):
		_, why = call("orca worktree create --name x", tool="PowerShell")
		self.assertIn("subagent (the Agent tool)", why)
		self.assertIn("--worktree new-child", why)

	def test_allows_the_right_routes_factory_start_and_mere_mentions(self):
		for command in ALLOWED:
			with self.subTest(command=command):
				self.assertEqual((0, ""), call(command))

	def test_the_hook_line_blocks_only_on_the_guards_own_refusal(self):
		"""Python and the launcher exit 2 on their own (a missing file, an unknown command): that must not block every call."""
		with tempfile.TemporaryDirectory() as tmp:
			launcher = Path(tmp) / "factory"
			for code, want in ((guard.REFUSED, 2), (2, 0), (1, 0), (127, 0), (0, 0)):
				with self.subTest(code=code):
					launcher.write_text(f"#!/bin/sh\nexit {code}\n", encoding="utf-8", newline="\n")
					launcher.chmod(0o755)
					line = setup_bots.guard_command(Path(tmp).as_posix())
					self.assertEqual(want, subprocess.run([host.find_bash(), "-c", line], capture_output=True).returncode)

	def test_fails_open_on_input_it_cannot_read(self):
		for text in ("", "not json", "[]", '{"tool_input": {}}', '{"tool_input": {"command": 5}}'):
			with self.subTest(text=text):
				self.assertEqual(0, guard.run(io.StringIO(text), io.StringIO()))


if __name__ == "__main__":
	unittest.main()
