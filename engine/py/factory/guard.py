"""`factory guard`: the Claude Code PreToolUse hook `factory setup-bots` installs in each station bot's home (#86). It reads
the tool call Claude Code sends on stdin ({"tool_name": ..., "tool_input": {"command": ...}}) and refuses, with exit code
REFUSED and its reason on stderr, a shell command that makes a workspace the wrong way: `orca worktree create`, or `orca
orchestration worker-start` with a `--worktree` that makes a workspace other than `new-child` (only new-child and
new-top-level make one: src/main/runtime/rpc/methods/orchestration/worker/start/launch/worker-start-validation.ts in
github.com/stablyai/orca). `factory start` calls Orca from Python, which the hook does not see.

It fails open: input it cannot read allows the call, since a broken guard in every bot's home would stop the factory. For
the same reason the refusal is its own exit code, which only the hook's command line turns into Claude Code's blocking 2
(setup_bots.guard_command): Python and the launcher give 2 on their own, for a missing file or an unknown command.
"""
from __future__ import annotations

import json
import re
import sys
from typing import TextIO

# `orca` where a command starts (line start, after ; & | ( { $( or a PowerShell `$var =`), as a bare name or a path, quoted
# or not, so text that only mentions it (a grep pattern, a commit message) is not a call. Its arguments run to the end of
# the line: a `--spec 'a; b'` before `--worktree` must not hide it. They are a lookahead, so a second call on the line is
# still found.
_CALL = re.compile(r"""(?:^|[;&|({]|\$\(|\$\w+\s*=)\s*(?:&\s*)?["']?(?:[^\s"';&|]*[/\\])?orca(?:\.exe|\.cmd)?["']?(?=(?P<args>[^\n]*))""",
	re.MULTILINE | re.IGNORECASE)
_WORKTREE = re.compile(r"""--worktree(?:=|\s+)["']?(?P<value>[^\s"']+)""")

REFUSED = 42  # the hook's command line maps it to 2
REASON = ("factory guard: refused, a bot makes no workspace of its own (#86). A helper that only reads (a second opinion, "
	"a search) is a Claude Code subagent (the Agent tool): it runs inside this chat and needs no workspace. A helper that "
	"writes code at the same time as others starts with `orca orchestration worker-start --worktree new-child` under "
	"the run's workspace. See factory/RUN.md.")


def refused(command: str) -> bool:
	"""True when `command` makes a workspace the wrong way."""
	for call in _CALL.finditer(command):
		args = call["args"]
		if re.match(r"\s+worktree\s+create\b", args):
			return True
		if re.match(r"\s+orchestration\s+worker-start\b", args):
			where = _WORKTREE.search(args)
			if where and where["value"].startswith("new") and where["value"] != "new-child":
				return True
	return False


def run(stdin: TextIO | None = None, err: TextIO | None = None) -> int:
	try:
		command = json.load(stdin or sys.stdin)["tool_input"]["command"]
		if isinstance(command, str) and refused(command):
			print(REASON, file=err or sys.stderr)
			return REFUSED
	except Exception:  # fail open, see the module docstring
		pass
	return 0
