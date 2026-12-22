"""The gate's second scan (GHSA-6mwg-55mf-873w): gitleaks' rules match bytes, so the UTF-16 and UTF-32 text a branch adds is
written as UTF-8 to a repository of its own, which gitleaks then scans as it scans the branch.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import IO

# 8 ASCII characters or more, each with the NUL bytes that follow it in UTF-16 or UTF-32. Big-endian text matches too, from its
# first character's last byte. No BOM is needed, and the text may start anywhere: PowerShell 5's `>>` adds UTF-16 to a UTF-8 file.
WIDE_TEXT = re.compile(rb"(?P<utf16>(?:[\x01-\x7f]\0){8,})|(?:[\x01-\x7f]\0\0\0){8,}")
PIECE = 4096  # a whole number of characters in both encodings
NEW_COMMITS = ("--glob=refs/new/*", "--not", "--glob=refs/old/*")
NO_FILE = (b"000000", b"160000")  # the modes of a missing file and a submodule


class Failed(Exception):
	"""Git could not read the branch's files or write the repository."""


def _git(folder: Path, *args: str, stdin: bytes | IO[bytes] = b"") -> bytes:
	source = {"input": stdin} if isinstance(stdin, bytes) else {"stdin": stdin}
	r = subprocess.run(["git", "-C", str(folder), *args], capture_output=True, **source)
	if r.returncode != 0:
		raise Failed(f"git {' '.join(args)} exited {r.returncode}")
	return r.stdout


def _encodings(data: bytes) -> list[tuple[str, int]]:
	"""(codec, offset of its first character) of the wide text in `data`. ASCII alone does not tell the byte order, so both are given."""
	found = set()
	for run in WIDE_TEXT.finditer(data):
		size = 2 if run["utf16"] else 4
		found |= {(f"utf-{size * 8}-le", run.start() % size), (f"utf-{size * 8}-be", (run.start() + 1) % size)}
	return sorted(found)


def _as_utf8(data: bytes, codec: str, start: int) -> bytes:
	# In pieces: the decoder copies its whole input at each invalid character, so a large binary would take minutes.
	return b"".join(data[i:i + PIECE].decode(codec, "replace").encode() for i in range(start, len(data), PIECE))


def _changes(gitdir: Path, commits: str) -> dict[bytes, list[tuple[bytes, bytes | None, bytes]]]:
	"""The (path, old blob or None, new blob) of each file a commit adds or changes, by commit; a merge against its first parent."""
	fields = iter(_git(gitdir, "diff-tree", "--stdin", "-r", "-z", "--root", "--diff-merges=first-parent",
		stdin=_git(gitdir, "rev-list", commits)).split(b"\0"))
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


def _commit(out: IO[bytes], ref: str, message: bytes, files: list[tuple[bytes, bytes]], parent: str = "") -> None:
	"""One commit for `git fast-import`."""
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
		def read(blob: bytes) -> bytes:
			blobs.stdin.write(blob + b"\n")
			blobs.stdin.flush()
			head = blobs.stdout.readline().split()
			if len(head) != 3:  # "<id> missing"
				raise Failed("git cat-file could not read a file of the branch")
			return blobs.stdout.read(int(head[2]) + 1)[:-1]

		for commit, changes in _changes(gitdir, commits).items():
			files: dict[tuple[str, int], tuple[list, list]] = {}  # by encoding: the (path, text) lists before and after
			for path, old, new in changes:
				data = read(new)
				encodings = _encodings(data)
				was = read(old) if encodings and old else None
				for codec, start in encodings:
					before, after = files.setdefault((codec, start), ([], []))
					after.append((path, _as_utf8(data, codec, start)))
					if was is not None:
						before.append((path, _as_utf8(was, codec, start)))
			for before, after in files.values():
				_commit(out, f"refs/old/{count}", b"", before)
				_commit(out, f"refs/new/{count}", commit, after, parent=f"refs/old/{count}")
				count += 1
	if not count:
		return None
	repo = own / "decoded.git"
	_git(own, "init", "-q", "--bare", "--template=", str(repo))
	with open(stream, "rb") as lines:
		# Any name a commit can hold: on Windows `git init` sets core.ignorecase, and fast-import would then keep one of two names
		# that differ only in case; with core.protectNTFS it refuses a name with a backslash.
		_git(repo, "-c", "core.ignorecase=false", "-c", "core.protectNTFS=false", "fast-import", "--quiet", stdin=lines)
	return repo
