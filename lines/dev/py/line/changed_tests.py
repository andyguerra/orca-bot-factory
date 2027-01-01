"""changed-tests <sha>: the test files that were on the base branch and in which the commit changed or removed lines, one
per line, for the Reviewer to judge. It compares the commit with its merge base with origin/<base>, and only informs: any
list exits 0. When git cannot compare the two it refuses, since an empty list would read as "no old test was touched"."""
from __future__ import annotations

from fnmatch import fnmatchcase

from factory import host
from factory.context import Context
from factory.errors import Die, Usage

from . import worktree

FOLDER = "tests"
NAMES = ("test_*.py", "*_test.*", "*.test.*", "*.spec.*", "*Tests.cs", "*-test.sh")


def _named_as_test(path: str) -> bool:
	return any(fnmatchcase(path.split("/")[-1], pattern) for pattern in NAMES)


def _is_test(path: str) -> bool:
	return FOLDER in path.split("/")[:-1] or _named_as_test(path)


def _stopped_being_a_test(old: str, new: str) -> bool:
	"""A renamed test that lost its test name counts even inside a tests folder: runners find tests by name."""
	return not _is_test(new) or (_named_as_test(old) and not _named_as_test(new))


def run(ctx: Context, args: list[str]) -> int:
	if len(args) != 1:
		raise Usage("changed-tests <sha>")
	base = f"origin/{worktree.base(ctx)}"

	def git(*cmd: str) -> str:
		r = host.git(ctx.repo_root, *cmd)
		if r.returncode != 0:
			raise Die(f"cannot compare {args[0]} with {base}: git {cmd[0]}: {r.stderr.strip() or 'no common commit'}")
		return r.stdout

	sha = git("rev-parse", "--verify", "--end-of-options", f"{args[0]}^{{commit}}").strip()
	fork = git("merge-base", base, sha).strip()
	if fork == sha:
		raise Die(f"{args[0]} is already on {base}, so there is nothing to compare: give the pull request's own commit")
	diff = ("diff-tree", "-r", "-M", "-z")
	deleted = set(git(*diff, "--diff-filter=D", "--name-only", fork, sha).split("\0"))
	fields = iter(git(*diff, "--diff-filter=a", "--numstat", fork, sha).split("\0")[:-1])
	found = []
	for field in fields:
		_, removed, old = field.split("\t", 2)
		new = old
		if not old:  # a rename: the old and the new path follow as fields of their own
			old, new = next(fields), next(fields)
		if not _is_test(old):
			continue
		if removed == "-" and old not in deleted and git("rev-parse", f"{fork}:{old}") == git("rev-parse", f"{sha}:{new}"):
			removed = "0"  # git counts no lines in a binary file, even one that only moved or changed mode
		gone = old in deleted or _stopped_being_a_test(old, new)
		if removed == "0" and not gone:
			continue
		notes = []
		if old in deleted:
			notes.append("deleted")
		if new != old:
			notes.append(f"renamed to {new}")
			if gone:
				notes.append("no longer a test")
		notes.append("binary, lines not counted" if removed == "-" else f"{removed} changed or removed")
		found.append(f"{old}: {', '.join(notes)}")
	print("\n".join(found) or f"no old test file has changed or removed lines between {fork[:9]} and {sha[:9]}")
	return 0
