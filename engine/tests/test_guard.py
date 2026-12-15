"""`factory guard`, the PreToolUse hook in each station bot's home: it refuses a command that makes a workspace the wrong
way and allows everything else (#86)."""
from __future__ import annotations

import io
import json
import unittest

from factory import guard

REFUSED = [
	"orca worktree create --repo path:D:/p --name helper",
	"cd D:/p && orca worktree create --name x --json",
	'& "C:\\Users\\a\\AppData\\Local\\Programs\\orca\\orca.exe" worktree create --name x',
	"git status; /usr/local/bin/orca worktree create --name x",
	"orca orchestration worker-start --worktree new-top-level --agent claude --spec 'read the code'",
	"orca orchestration worker-start --agent claude --worktree=new --spec x",
	"echo start\norca orchestration worker-start --repo path:D:/p --worktree new-top-level --agent claude --spec x",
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
				self.assertEqual(2, call(command)[0])

	def test_the_refusal_names_both_right_routes(self):
		_, why = call("orca worktree create --name x", tool="PowerShell")
		self.assertIn("subagent (the Agent tool)", why)
		self.assertIn("--worktree new-child", why)

	def test_allows_the_right_routes_factory_start_and_mere_mentions(self):
		for command in ALLOWED:
			with self.subTest(command=command):
				self.assertEqual((0, ""), call(command))

	def test_fails_open_on_input_it_cannot_read(self):
		for text in ("", "not json", "[]", '{"tool_input": {}}', '{"tool_input": {"command": 5}}'):
			with self.subTest(text=text):
				self.assertEqual(0, guard.run(io.StringIO(text), io.StringIO()))


if __name__ == "__main__":
	unittest.main()
