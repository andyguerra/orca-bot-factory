"""The design checks of the factory's own Python code (engine/py and lines/*/py), run by verify.sh:

- Ruff, with the rules in pyproject.toml.
- Exceptions to a rule can only shrink: no rule has more of them than main had where the branch left it. So a lower limit
  comes with simpler code, not with new exceptions.

Usage: python -I design_checks.py <main's ref>
"""
from __future__ import annotations

import io
import json
import re
import subprocess
import sys
import tarfile
import tempfile
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import setup_ruff

SETTINGS = "pyproject.toml"
# Clears what the settings, and .gitignore, except file by file.
NO_FILE_EXCEPTIONS = ("--no-respect-gitignore", "--config", "lint.per-file-ignores={}", "--config", "exclude=[]",
	"--config", "lint.exclude=[]", "--config", 'include=["*.py"]')


class Unreadable(Exception):
	"""A comparison that can't be made. The gate fails on it and says why."""


def run_ruff(ruff: Path, tree: Path, *args: str) -> subprocess.CompletedProcess:
	"""No cache: it would leave a folder in the workspace."""
	code = [p.relative_to(tree).as_posix() for p in (tree / "engine/py", *sorted(tree.glob("lines/*/py")))]
	r = subprocess.run([str(ruff), "check", "--no-cache", "--config", SETTINGS, *args, *code], cwd=tree,
		capture_output=True, text=True, encoding="utf-8")
	if r.returncode not in (0, 1):  # 1: it found something
		raise Unreadable(f"Ruff stopped: {r.stderr.strip()}")
	return r


def findings(ruff: Path, tree: Path, *args: str) -> Counter[str]:
	return Counter(f["code"] for f in json.loads(run_ruff(ruff, tree, "--output-format", "json", *args).stdout))


def exceptions(ruff: Path, tree: Path) -> Counter[str]:
	"""Ruff's comments, of every form, are what --ignore-noqa counts."""
	return findings(ruff, tree, "--ignore-noqa", *NO_FILE_EXCEPTIONS) - findings(ruff, tree)


def uncounted(ruff: Path, tree: Path) -> bool:
	"""Whether the settings except a file in a way exceptions() can't count: no flag of Ruff's clears the two extend- keys."""
	shown = run_ruff(ruff, tree, *NO_FILE_EXCEPTIONS, "--show-settings").stdout
	return "\nlinter.per_file_ignores = {}\n" not in shown or "\nfile_resolver.extend_exclude = []\n" not in shown


def rules_on(ruff: Path, tree: Path) -> set[str]:
	shown = run_ruff(ruff, tree, "--show-settings").stdout
	block = re.search(r"^linter\.rules\.enabled = \[\n(.*?)^\]", shown, re.M | re.S)
	if not block:
		raise Unreadable("Ruff's --show-settings has no list of the rules that are on")
	return set(re.findall(r"\(([A-Z]+\d+)\)", block[1]))


def git(repo: Path, *args: str) -> bytes:
	r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True)
	if r.returncode != 0:
		raise Unreadable(r.stderr.decode("utf-8", "replace").strip() or f"git {args[0]} failed")
	return r.stdout


def allowed(ruff: Path, repo: Path, base: str) -> dict[str, int]:
	"""How many exceptions each rule may have: main's number, for the rules main has on. The others have no limit yet."""
	fork = git(repo, "merge-base", base, "HEAD").decode().strip()
	if not git(repo, "ls-tree", fork, SETTINGS):
		return {}
	with tempfile.TemporaryDirectory() as tmp:
		with tarfile.open(fileobj=io.BytesIO(git(repo, "archive", fork, SETTINGS, "engine", "lines"))) as t:
			t.extractall(tmp, filter="data")
		had = exceptions(ruff, Path(tmp))
		return {rule: had[rule] for rule in rules_on(ruff, Path(tmp))}


def grown(now: Counter[str], limit: dict[str, int]) -> list[str]:
	return [f"{rule}: {n} exception{'s' if n > 1 else ''}, but main has {limit[rule]}. They can only shrink: simplify the code instead"
		for rule, n in sorted(now.items()) if n > limit.get(rule, n)]


def check(repo: Path, base: str, ruff: Path) -> int:
	try:
		found = run_ruff(ruff, repo, "--output-format", "concise")
		if found.returncode != 0:
			print(found.stdout.strip())
			return 1
		if uncounted(ruff, repo):
			print(f"{SETTINGS}: extend-per-file-ignores and extend-exclude can't be counted: use per-file-ignores")
			return 1
		now = exceptions(ruff, repo)
	except Unreadable as e:
		print(e)
		return 1
	try:
		more = grown(now, allowed(ruff, repo, base))
	except Unreadable as e:
		print(f"cannot compare the exceptions with {base}: {e}")
		return 1
	print("\n".join(more), end="\n" if more else "")
	return 1 if more else 0


def main(repo: Path, base: str) -> int:
	ruff = setup_ruff.path(repo)
	if not ruff.is_file():
		print(f"Ruff {setup_ruff.VERSION} is not installed: run `{setup_ruff.SETUP}`")
		return 1
	return check(repo, base, ruff)


if __name__ == "__main__":
	sys.stdout.reconfigure(encoding="utf-8")
	sys.exit(main(Path(__file__).resolve().parents[2], sys.argv[1]))
