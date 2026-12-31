"""The type check of the factory's own Python code, one of the design checks (design_checks.py): mypy with its normal
settings, and in strict mode for the modules on the list in pyproject.toml, for Windows and for Linux whatever machine it
runs on, and the ignores that except a line from it.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
import tokenize
import tomllib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Iterator

PLATFORMS = {"win32": "Windows", "linux": "Linux"}
LIST = "pyproject.toml"
# All of mypy's settings but the strict list: strict_modules() lets the file hold nothing else, so it can't except a file.
# docs/INSTALL.md promises Python 3.9; 3.10 is the oldest this mypy checks for.
SETTINGS = ("--config-file", LIST, "--cache-dir", os.devnull, "--no-site-packages", "--explicit-package-bases", "--no-error-summary",
	"--python-version", "3.10", "--warn-unused-ignores", "--warn-redundant-casts", "--enable-error-code", "ignore-without-code")
# What `mypy --strict` adds to SETTINGS, one by one: `strict = true` for one module turns strict mode on for all of them.
STRICT = {"check_untyped_defs": True, "disallow_any_generics": True, "disallow_incomplete_defs": True,
	"disallow_subclassing_any": True, "disallow_untyped_calls": True, "disallow_untyped_decorators": True,
	"disallow_untyped_defs": True, "extra_checks": True, "implicit_reexport": False, "strict_equality": True,
	"warn_return_any": True}
IGNORE = re.compile(r"# type: ignore\[([\w-]+(?:, ?[\w-]+)*)\]  # \S.*")
EXCEPTS = re.compile(r"#\s*(?:type:\s*ignore|mypy:)")


def strict_modules(tree: Path) -> set[str]:
	"""The modules on the strict list. ValueError when the settings can't be read or hold more than the list."""
	settings = tree / LIST
	try:
		mypy = tomllib.loads(settings.read_text(encoding="utf-8")).get("tool", {}).get("mypy") if settings.is_file() else None
	except ValueError as e:
		raise ValueError(f"{LIST}: {e}") from e
	if mypy is None:
		return set()
	try:
		modules = mypy["overrides"][0]["module"]
	except (KeyError, IndexError, TypeError):
		modules = None
	if not isinstance(modules, list) or mypy != {"overrides": [{"module": modules, **STRICT}]}:
		raise ValueError(f"{LIST}: [tool.mypy] may hold nothing but the strict list: one [[tool.mypy.overrides]] with `module`, "
			"a list, and the settings of STRICT in tools/dev/type_checks.py")
	return set(modules)


def _run(mypy: Path, tree: Path, platform: str, code: list[str]) -> list[str]:
	# mypy follows sys.platform by itself, but not host.WINDOWS, which is how the code asks for its platform.
	windows = "--always-true" if platform == "win32" else "--always-false"
	r = subprocess.run([sys.executable, "-P", "-m", "mypy", *SETTINGS, "--platform", platform, windows, "WINDOWS", *code], cwd=tree,
		env={**os.environ, "PYTHONPATH": str(mypy), "MYPYPATH": os.pathsep.join(code), "PYTHONUTF8": "1"},
		capture_output=True, text=True, encoding="utf-8")
	if r.returncode == 0:  # what it says then is only notes
		return []
	return (r.stdout + r.stderr).splitlines() or [f"mypy exited {r.returncode} and said nothing"]


def errors(mypy: Path, tree: Path) -> list[str]:
	"""What mypy finds, each once. Each line is checked on its own with the engine: they all name their package `line`."""
	jobs = [(platform, ["engine/py", p.relative_to(tree).as_posix()]) for p in sorted(tree.glob("lines/*/py")) for platform in PLATFORMS]
	with ThreadPoolExecutor() as pool:
		results = list(pool.map(lambda job: _run(mypy, tree, *job), jobs))
	on: dict[str, set[str]] = {}
	for (platform, _), lines in zip(jobs, results):
		for line in lines:
			on.setdefault(line, set()).add(PLATFORMS[platform])
	return [line if len(where) == len(PLATFORMS) else f"{line} (on {where.pop()} only)" for line, where in on.items()]


def _exceptions(tree: Path) -> Iterator[tuple[str, str]]:
	for p in sorted([*tree.glob("engine/py/**/*.py"), *tree.glob("lines/*/py/**/*.py")]):
		with open(p, "rb") as f:
			for t in tokenize.tokenize(f.readline):
				if t.type == tokenize.COMMENT and EXCEPTS.search(t.string):
					yield f"{p.relative_to(tree).as_posix()}:{t.start[0]}", t.string


def malformed(tree: Path) -> list[str]:
	return [f"{place}: `{comment}`: write `# type: ignore[<error code>]  # <reason>` on the line it is for"
		for place, comment in _exceptions(tree) if not IGNORE.fullmatch(comment)]


def ignores(tree: Path) -> dict[str, list[str]]:
	places: dict[str, list[str]] = {}
	for place, comment in _exceptions(tree):
		if m := IGNORE.fullmatch(comment):
			for code in m[1].split(","):
				places.setdefault(code.strip(), []).append(place)
	return places
