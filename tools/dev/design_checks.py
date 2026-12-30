"""The design checks of the factory's own Python code (engine/py and lines/*/py), run by verify.sh:

- Ruff, with the rules in pyproject.toml.
- mypy, for the types (type_checks.py), in strict mode for the modules on the list in pyproject.toml. The list only grows, and
  a new module has to be on it.
- Exceptions to a rule, and mypy's ignores, can only shrink: no rule has more of them than main had where the branch left it.
- The layers stay apart (apart()): the engine, the lines, and one module each for GitHub and Orca.

Usage: python -I design_checks.py <main's ref>
"""
from __future__ import annotations

import ast
import contextlib
import io
import json
import os
import re
import subprocess
import sys
import tarfile
import tempfile
import tokenize
import tomllib
from collections import Counter, defaultdict
from pathlib import Path
from typing import Iterator

sys.path.insert(0, str(Path(__file__).resolve().parent))
import setup_mypy
import setup_ruff
import type_checks

SETTINGS = "pyproject.toml"
NO_FILE_EXCEPTIONS = ("--no-respect-gitignore", "--config", "lint.per-file-ignores={}", "--config", "exclude=[]",
	"--config", "lint.exclude=[]", "--config", 'include=["*.py"]')
# Ruff reports nothing for a useless `# noqa` where one of these is: RUF100 excepted by its code, or a whole file with no code.
UNCOUNTED_COMMENT = re.compile(r"(?i:noqa)\s*:\s*(?:[A-Z]+[0-9]+[,\s]+)*RUF100|(?:ruff|(?i:flake8))\s*:\s*(?i:noqa)\b(?!\s*:)")

ENGINE = "engine/py"
GITHUB, ORCA, HOST = (f"{ENGINE}/factory/{name}.py" for name in ("github", "orca", "host"))
MAY_IMPORT_GITHUB = {GITHUB, f"{ENGINE}/factory/cli.py", f"{ENGINE}/factory/trackers.py",
	f"{ENGINE}/factory/has_orca_news.py"}  # the one exception, until #175 deletes that file
PROGRAM = re.compile(r"(?:.*[\\/])?(gh|orca)(?:\.exe|\.cmd)?", re.I | re.S)
API = re.compile(r"://api\.github\.com|^api\.github\.com$", re.I)
STARTS = {"run", "Popen", "call", "check_call", "check_output", "getoutput", "getstatusoutput", "system", "popen"}
FINDS_ORCA = {"find_orca", "orca_program"}  # host.py's


class Unreadable(Exception):
	"""A comparison that can't be made. The gate fails on it and says why."""


def roots(tree: Path) -> list[Path]:
	return [tree / ENGINE, *sorted(tree.glob("lines/*/py"))]


def run_ruff(ruff: Path, tree: Path, *args: str) -> subprocess.CompletedProcess:
	"""No cache: it would leave a folder in the workspace."""
	code = [p.relative_to(tree).as_posix() for p in roots(tree)]
	r = subprocess.run([str(ruff), "check", "--no-cache", "--config", SETTINGS, *args, *code], cwd=tree,
		capture_output=True, text=True, encoding="utf-8")
	if r.returncode not in (0, 1):  # 1: it found something
		raise Unreadable(f"Ruff stopped: {r.stderr.strip()}")
	return r


def findings(ruff: Path, tree: Path, *args: str) -> Counter[tuple[str, str, int]]:
	return Counter((f["code"], Path(os.path.relpath(f["filename"], tree)).as_posix(), f["location"]["row"])
		for f in json.loads(run_ruff(ruff, tree, "--output-format", "json", *args).stdout))


def exceptions(ruff: Path, tree: Path) -> dict[str, list[str]]:
	"""Ruff's comments, of every form, are what --ignore-noqa counts."""
	places = defaultdict(list)
	for code, file, line in sorted((findings(ruff, tree, "--ignore-noqa", *NO_FILE_EXCEPTIONS) - findings(ruff, tree)).elements()):
		places[code].append(f"{file}:{line}")
	return places


def uncounted(ruff: Path, tree: Path) -> bool:
	"""Whether the settings except a file in a way exceptions() can't count: no flag of Ruff's clears the two extend- keys."""
	shown = run_ruff(ruff, tree, *NO_FILE_EXCEPTIONS, "--show-settings").stdout
	return "\nlinter.per_file_ignores = {}\n" not in shown or "\nfile_resolver.extend_exclude = []\n" not in shown


def uncounted_comments(tree: Path) -> list[str]:
	found = []
	for root in roots(tree):
		for p in sorted(root.rglob("*.py")):
			with open(p, "rb") as f:
				found += [f"{p.relative_to(tree).as_posix()}:{t.start[0]}: `{t.string}` hides exceptions no longer needed: "
					"name the rule it is for, and never RUF100" for t in tokenize.tokenize(f.readline)
					if t.type == tokenize.COMMENT and UNCOUNTED_COMMENT.search(t.string)]
	return found


def extends(tree: Path) -> bool:
	"""Whether the settings are partly in another file, which allowed() doesn't take from main."""
	return "extend" in tomllib.loads((tree / SETTINGS).read_text(encoding="utf-8")).get("tool", {}).get("ruff", {})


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


@contextlib.contextmanager
def fork_tree(repo: Path, base: str) -> Iterator[Path]:
	fork = git(repo, "merge-base", base, "HEAD").decode().strip()
	settings = [SETTINGS] if git(repo, "ls-tree", fork, SETTINGS) else []
	with tempfile.TemporaryDirectory() as tmp:
		with tarfile.open(fileobj=io.BytesIO(git(repo, "archive", fork, *settings, "engine", "lines"))) as t:
			t.extractall(tmp, filter="data")
		yield Path(tmp)


def allowed(ruff: Path, repo: Path, base: str) -> dict[str, int]:
	"""How many exceptions each rule may have: main's number, for the rules main has on. The others have no limit yet."""
	with fork_tree(repo, base) as was:
		if not (was / SETTINGS).is_file():
			return {}
		had = exceptions(ruff, was)
		return {rule: len(had.get(rule, ())) for rule in rules_on(ruff, was)}


def grown(now: dict[str, list[str]], limit: dict[str, int]) -> list[str]:
	return [f"{rule}: {len(places)} exception{'s' if len(places) > 1 else ''}, but main has {limit[rule]}. They can only shrink: "
		f"simplify the code instead. The branch's: {', '.join(places)}"
		for rule, places in sorted(now.items()) if len(places) > limit.get(rule, len(places))]


def modules(root: Path) -> dict[str, Path]:
	"""Each module under `root` by the name code imports it with."""
	found = {}
	for p in sorted(root.rglob("*.py")):
		parts = p.relative_to(root).with_suffix("").parts
		found[".".join(parts[:-1] if parts[-1] == "__init__" else parts)] = p
	return found


def imported(node: ast.AST, package: str) -> Iterator[list[str]]:
	"""The modules an import statement may mean, the likeliest first: in `from a import b`, b is a module or a name in a."""
	if isinstance(node, ast.Import):
		yield from ([a.name] for a in node.names)
	elif isinstance(node, ast.ImportFrom):
		above = package.split(".")[:len(package.split(".")) - node.level + 1] if node.level else []
		base = ".".join([*above, *([node.module] if node.module else [])])
		yield from ([f"{base}.{a.name}", base] for a in node.names)


def program(node: ast.AST, shell: bool = False) -> str | None:
	"""gh or orca, when `node` stands for that program: its name or path (in a shell command, the first word), a call that
	finds it, or an `exe` attribute, which only Orca objects have."""
	if isinstance(node, ast.JoinedStr) and node.values:
		node = node.values[0]
	if isinstance(node, ast.Constant) and isinstance(node.value, str):
		m = PROGRAM.fullmatch((node.value.split() or [""])[0] if shell else node.value)
		return m[1].lower() if m else None
	if isinstance(node, ast.Call):
		if called(node) in FINDS_ORCA:
			return "orca"
		return program(node.args[0]) if called(node) == "which" and node.args else None
	return "orca" if isinstance(node, ast.Attribute) and node.attr == "exe" else None


def called(node: ast.Call) -> str:
	return getattr(node.func, "attr", getattr(node.func, "id", ""))


def runs(code: ast.Module) -> Iterator[tuple[int, str, bool]]:
	"""(line, gh or orca, whether it is only looked for) for each command written out in the code: a list that begins with the
	program, or the first argument of a call that starts one. A command put together in another way isn't seen."""
	not_commands = set()  # looped over or searched
	for node in ast.walk(code):
		if isinstance(node, (ast.For, ast.comprehension)):
			not_commands.add(id(node.iter))
		elif isinstance(node, ast.Compare):
			not_commands.update(map(id, node.comparators))
	for node in ast.walk(code):
		found, finds = None, False
		if isinstance(node, ast.List) and node.elts and id(node) not in not_commands:
			found = program(node.elts[0])
		elif isinstance(node, ast.Call) and called(node) in STARTS and node.args:
			first = node.args[0]
			found = program(first.elts[0]) if isinstance(first, ast.Tuple) and first.elts else program(first, shell=True)
		elif isinstance(node, ast.Call):
			found, finds = program(node), True
		if found:
			yield node.lineno, found, finds


def doors(file: str, code: ast.Module) -> Iterator[str]:
	docs = {id(n.value) for n in ast.walk(code) if isinstance(n, ast.Expr)}
	for node in ast.walk(code):
		if file != GITHUB and isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docs \
				and API.search(node.value):
			yield f"{file}:{node.lineno}: one door to GitHub: calls its API. Put the call in {GITHUB}, behind a method of ports.py"
	for line, name, finds in runs(code):
		if name == "gh" and file != GITHUB:
			yield f"{file}:{line}: one door to GitHub: runs gh. Put the call in {GITHUB}, behind a method of ports.py"
		if name == "orca" and file != ORCA and not (finds and file == HOST):
			yield f"{file}:{line}: one door to Orca: runs orca. Put the call in a method of Orca in {ORCA}"


def cycles(graph: dict[str, dict[str, int]]) -> Iterator[str]:
	"""A shortest cycle through each module that is in one, unless a cycle already named has one of its modules."""
	named: set[str] = set()
	for start in sorted(graph):
		paths, seen = [[start]], set()
		while paths:
			path = paths.pop(0)
			if start in graph[path[-1]]:
				if not named & set(path):
					named.update(path)
					steps = [f"{a}:{graph[a][b]} imports {b}" for a, b in zip(path, [*path[1:], start])]
					yield f"cycle: {', '.join(steps)}. Move what they share to a module of its own, or pass it in as an argument"
				break
			paths += [[*path, to] for to in graph[path[-1]] if to not in seen]
			seen.update(graph[path[-1]])


def apart(tree: Path) -> list[str]:
	"""What breaks the layers. Every import statement counts, also one inside a function or for type checking only. Not seen:
	importlib, with which cli.py finds the installed line's commands, and the package an import loads on its way to a module."""
	layers = {root: modules(root) for root in roots(tree)}
	engine = tree / ENGINE
	problems, graph = [], {}
	for root, names in layers.items():
		order = [root, *(r for r in layers if r != root)]  # every line's package is called `line`: its own comes first
		for name, p in names.items():
			file = p.relative_to(tree).as_posix()
			try:
				code = ast.parse(p.read_bytes())
			except (SyntaxError, ValueError) as e:
				raise Unreadable(f"{file} can't be read as Python: {e}") from e
			package = name if p.name == "__init__.py" else name.rpartition(".")[0]
			graph[file] = {}
			problems += doors(file, code)
			for node in ast.walk(code):
				for candidates in imported(node, package):
					owner, target = next(((r, layers[r][c].relative_to(tree).as_posix()) for c in candidates for r in order
						if c in layers[r]), (None, ""))
					if not owner:
						continue
					graph[file].setdefault(target, node.lineno)
					if owner not in (root, engine):
						problems.append(f"{file}:{node.lineno}: layers: " + (
							f"the engine imports {target}, of a line. Have the line pass it in, or move it to the engine" if root == engine
							else f"a line imports {target}, of another line. Move what both need to the engine"))
					if target == GITHUB and file not in MAY_IMPORT_GITHUB:
						problems.append(f"{file}:{node.lineno}: one door to GitHub: imports {GITHUB}. Use the Tracker and the Forge of "
							"ports.py, which the command is handed")
	return [*dict.fromkeys(problems), *cycles(graph)]


def check(repo: Path, base: str, ruff: Path) -> int:
	try:
		problems = apart(repo)
	except Unreadable as e:
		problems = [str(e)]
	print("\n".join(problems), end="\n" if problems else "")
	return check_ruff(repo, base, ruff) or (1 if problems else 0)


def check_ruff(repo: Path, base: str, ruff: Path) -> int:
	try:
		found = run_ruff(ruff, repo, "--output-format", "concise")
		if found.returncode != 0:
			print(found.stdout.strip())
			return 1
		if uncounted(ruff, repo):
			print(f"{SETTINGS}: extend-per-file-ignores and extend-exclude can't be counted: use per-file-ignores")
			return 1
		if extends(repo):
			print(f"{SETTINGS}: extend can't be compared with main: put the settings in {SETTINGS} itself")
			return 1
		if hidden := uncounted_comments(repo):
			print("\n".join(hidden))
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


def module_names(tree: Path) -> set[str]:
	return {name for root in roots(tree) for name in modules(root)}


def unlisted(repo: Path, strict: set[str], was: Path) -> list[str]:
	"""What is wrong with the strict list, against the one main had. An entry `line.x` is for the x of every line."""
	try:
		had = type_checks.strict_modules(was)
	except ValueError as e:
		raise Unreadable(str(e)) from e
	now, old = module_names(repo), module_names(was)
	return [f"{name}: taken off the strict list in {SETTINGS}, which only grows: put it back" for name in sorted(had & now - strict)] + [
		f"{name}: a new module: add it to the list of strict modules in {SETTINGS}" for name in sorted(now - old - strict)] + [
		f"{name}: on the strict list in {SETTINGS}, but there is no such module" for name in sorted(strict - now)]


def check_types(repo: Path, base: str, mypy: Path) -> int:
	try:
		strict = type_checks.strict_modules(repo)
	except ValueError as e:
		print(e)
		return 1
	found = type_checks.errors(mypy, repo) or type_checks.malformed(repo)
	if not found:
		now = type_checks.ignores(repo)
		try:
			with fork_tree(repo, base) as was:
				had = type_checks.ignores(was)
				found = unlisted(repo, strict, was)
			found += grown(now, {code: len(had.get(code, ())) for code in now})
		except Unreadable as e:
			found = [f"cannot compare the ignores and the strict list with {base}: {e}"]
	print("\n".join(found), end="\n" if found else "")
	return 1 if found else 0


def main(repo: Path, base: str) -> int:
	ruff, mypy = setup_ruff.path(repo), setup_mypy.path(repo)
	failed = False
	if ruff.is_file():
		failed |= check(repo, base, ruff) != 0
	else:
		print(f"Ruff {setup_ruff.VERSION} is not installed: run `{setup_ruff.SETUP}`")
		failed = True
	if mypy.is_dir():
		failed |= check_types(repo, base, mypy) != 0
	else:
		print(f"the pinned mypy is not installed: run `{setup_mypy.SETUP}`")
		failed = True
	return 1 if failed else 0


if __name__ == "__main__":
	sys.stdout.reconfigure(encoding="utf-8")
	sys.exit(main(Path(__file__).resolve().parents[2], sys.argv[1]))
