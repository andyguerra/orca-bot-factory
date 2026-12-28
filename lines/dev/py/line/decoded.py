"""The gate's second scan (GHSA-6mwg-55mf-873w): gitleaks' rules match bytes, so the UTF-16 and UTF-32 text a branch adds is
written as UTF-8 to a repository of its own, which gitleaks then scans as it scans the branch.
"""
from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path
from typing import IO

# 8 ASCII characters or more, each with the NUL bytes that follow it in UTF-16 or UTF-32. Big-endian text matches too, from its
# first character's last byte. No BOM is needed, and the text may start anywhere: PowerShell 5's `>>` adds UTF-16 to a UTF-8 file.
WIDE_TEXT = re.compile(rb"(?P<utf16>(?:[\x01-\x7f]\0){8,})|(?:[\x01-\x7f]\0\0\0){8,}")
# What both scans read of the branch's commits: a root commit's files even with log.showRoot=false (an unrelated history merged
# in), and what only a merge adds, for which git otherwise prints no diff (#45). Git 2.31 or newer.
HISTORY = ("--root", "--diff-merges=first-parent")
NEW_COMMITS = ("--glob=refs/new/*", "--not", "--glob=refs/old/*")
FACT_KEYS = ("RuleID", "File", "Message")
NO_FILE = (b"000000", b"160000")  # the modes of a missing file and a submodule
# Each of these makes git use a repository, or a part of one, other than the one it is started in.
OTHER_REPOSITORY = ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY")


class Failed(Exception):
	"""Git could not read the branch's files or write the repository."""


def copy_env() -> dict[str, str]:
	"""Git gives a hook or an alias in a linked worktree a GIT_DIR, with which every git on the copy would write to and read the
	checkout's repository instead."""
	return {name: value for name, value in os.environ.items() if name not in OTHER_REPOSITORY}


def _git(folder: Path, *args: str, stdin: bytes | IO[bytes] = b"", env: dict[str, str] | None = None) -> bytes:
	given, source = (stdin, None) if isinstance(stdin, bytes) else (None, stdin)
	r = subprocess.run(["git", "-C", str(folder), *args], capture_output=True, env=env, input=given, stdin=source)
	if r.returncode != 0:
		raise Failed(f"git {' '.join(args)} exited {r.returncode}")
	return r.stdout


def _encodings(data: bytes) -> list[tuple[str, int]]:
	if b"\0" not in data:
		return []
	found = set()
	for run in WIDE_TEXT.finditer(data):
		size = 2 if run["utf16"] else 4
		found |= {(f"utf-{size * 8}-le", run.start() % size), (f"utf-{size * 8}-be", (run.start() + 1) % size)}
	return sorted(found)


def _changes(gitdir: Path, commits: str) -> dict[bytes, list[tuple[bytes, bytes | None, bytes]]]:
	fields = iter(_git(gitdir, "diff-tree", "--stdin", "-r", "-z", *HISTORY, stdin=_git(gitdir, "rev-list", commits)).split(b"\0"))
	by_commit: dict[bytes, list[tuple[bytes, bytes | None, bytes]]] = {}
	commit = b""
	for field in fields:
		if not field.startswith(b":"):
			commit = field
			continue
		old_mode, new_mode, old, new, _ = field[1:].split(b" ")
		path = next(fields)
		if new_mode not in NO_FILE:
			by_commit.setdefault(commit, []).append((path, None if old_mode in NO_FILE else old, new))
	return by_commit


def write_commit(out: IO[bytes], ref: str, message: bytes, files: list[tuple[bytes, bytes]], parent: str = "") -> None:
	out.write(f"commit {ref}\ncommitter factory <factory> 0 +0000\ndata {len(message)}\n".encode() + message + b"\n")
	if parent:
		out.write(f"from {parent}\n".encode())
	for path, text in files:
		quoted = path.replace(b"\\", b"\\\\").replace(b'"', b'\\"').replace(b"\n", b"\\n")
		out.write(b'M 100644 inline "%s"\ndata %d\n' % (quoted, len(text)) + text + b"\n")


def copy(gitdir: Path, commits: str, own: Path) -> Path | None:
	"""A repository in the folder `own` with the wide text of the files that `commits` add or change; None when they have none.
	NEW_COMMITS names its commits: one per real commit and encoding, with the real commit's id as message, over a parent with the
	same files as they were before, so that only added lines are scanned."""
	count = 0
	stream = own / "decoded.import"
	with open(stream, "wb") as out, subprocess.Popen(["git", "-C", str(gitdir), "cat-file", "--batch"], stdin=subprocess.PIPE,
			stdout=subprocess.PIPE) as blobs:
		ask, answer = blobs.stdin, blobs.stdout
		assert ask and answer  # both are pipes

		def read(blob: bytes) -> bytes:
			ask.write(blob + b"\n")
			ask.flush()
			head = answer.readline().split()
			if len(head) != 3:  # "<id> missing"
				raise Failed("git cat-file could not read a file of the branch")
			return answer.read(int(head[2]) + 1)[:-1]

		for commit, changes in _changes(gitdir, commits).items():
			files: dict[tuple[str, int], tuple[list, list]] = {}
			for path, old, new in changes:
				data = read(new)
				encodings = _encodings(data)
				was = read(old) if encodings and old else None
				for codec, start in encodings:
					before, after = files.setdefault((codec, start), ([], []))
					after.append((path, data[start:].decode(codec, "replace").encode()))
					if was is not None:
						before.append((path, was[start:].decode(codec, "replace").encode()))
			for before, after in files.values():
				write_commit(out, f"refs/old/{count}", b"", before)
				write_commit(out, f"refs/new/{count}", commit, after, parent=f"refs/old/{count}")
				count += 1
	if not count:
		return None
	# Not --bare: with safe.bareRepository=explicit git refuses a bare repository, but runs in a .git folder (git 2.44 or newer).
	_git(own, "init", "-q", "--template=", "decoded", env=copy_env())
	repo = own / "decoded" / ".git"
	with open(stream, "rb") as lines:
		# Any name a commit can hold: on Windows `git init` sets core.ignorecase, and fast-import would then keep one of two names
		# that differ only in case; with core.protectNTFS it refuses a name with a backslash.
		_git(repo, "-c", "core.ignorecase=false", "-c", "core.protectNTFS=false", "fast-import", "--quiet", stdin=lines, env=copy_env())
	return repo
