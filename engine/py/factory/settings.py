"""factory settings: every setting with the layer it comes from, the same as shell lines, and a check of one file.

  settings [<project>] [--json|--shell]   <project> is a folder in <home>/projects/; without it, the project of this factory/
  settings check <file>
Broken settings: the plain form and --json show what could be read, name the file and the line, and exit 1; --shell prints
nothing on stdout and exits 1, so that a script never goes on with half of them.
"""
from __future__ import annotations

import json
import shlex
import sys
from pathlib import Path

from . import config, context
from .errors import Die, Usage

SCHEMA = 1
USAGE = "settings [<project>] [--json|--shell] | settings check <file>"


def _project(name: str) -> Path:
	entry = config.home() / "projects" / name
	try:
		factory = Path(config.path_of(entry)) / "factory"
	except (OSError, ValueError):
		have = sorted(p.parent.name for p in config.home().glob("projects/*/path"))
		raise Die(f"no project {name!r} in {(config.home() / 'projects').as_posix()} (have: {', '.join(have) or 'none'})") from None
	if not factory.is_dir():
		raise Die(f"{(entry / 'path').as_posix()}: no factory in {factory.parent.as_posix()}")
	return factory


def check(file: Path, factory_dir: Path) -> list[str]:
	"""What is wrong with a config.sh, one "line N: problem" each. A name that is not in the list is refused too."""
	catalog = config.Catalog.read(factory_dir / "defaults" / "config.sh")
	if not file.is_file():
		raise Die(f"cannot read {file.as_posix()}: no such file")
	layer = config.read_layer("project", file, catalog, {name: s.default for name, s in catalog.named.items()})
	found = [(p.line or 0, p.text) for p in layer.problems] + [(n, f"{name} is not a setting") for name, n in layer.unknown.items()]
	return [f"line {n}: {text}" if n else text for n, text in sorted(found)]


def shell(cfg: config.Settings) -> str:
	"""NAME='value' lines for eval: every setting, the empty ones too, because the scripts run with `set -u`."""
	usable = cfg.config()
	usable.require_addresses()
	return "".join(f"{name}={shlex.quote(v.text)}\n" for name, v in cfg.values().items())


def as_json(s: config.Settings, factory_dir: Path) -> dict:
	def where(names: str) -> list[dict]:
		return [{"name": name, "file": layer.file.as_posix(), "line": n} for layer in s.layers for name, n in getattr(layer, names).items()]
	listed = [{"name": name, "value": v.text, "source": v.source, "file": v.file.as_posix(), "line": v.line,
		"home": s.catalog.find(name).home, "kind": s.catalog.find(name).kind} for name, v in s.values().items()]
	return {"schema": SCHEMA, "checkout": s.checkout.as_posix(), "entry": s.entry.as_posix() if s.entry else None, "commit": s.commit or None,
		"files": {"program": s.program.as_posix(), "project": [x.file.as_posix() for x in s.layers if x.source != "pc"],
			"pc": (s.entry / "config.sh").as_posix() if s.entry else None, "stations": (factory_dir / "stations.tsv").as_posix(),
			"roles": (factory_dir / "roles").as_posix()},
		"settings": listed, "unknown": where("unknown"), "ignored": where("ignored"), "left_over": s.left_over,
		"problems": [{"file": p.file.as_posix() if p.file else None, "line": p.line, "problem": p.text} for p in s.problems]}


def text(d: dict) -> str:
	width = max(len(x["name"]) for x in d["settings"])

	def source(x: dict) -> str:
		if x["home"] == "address" and not x["value"]:
			return "not set up on this PC"
		if x["source"] == "program":
			return "program"
		commit = f" {d['commit'][:7]}" if x["source"] == "project" else ""
		return f"{x['source']}{commit} {x['file']}" + (f":{x['line']}" if x["line"] else "")
	base = next(x["value"] for x in d["settings"] if x["name"] == "FACTORY_BASE")
	rules = f"origin/{base} at {d['commit']}" if d["commit"] else "not read"
	out = [f"Settings of {d['checkout']}", f"Project's rules: {rules}", f"PC folder: {d['entry'] or 'none'}", ""]
	out += [f"{x['name']:<{width}}  {x['value'] or '(empty)'}  [{source(x)}]" for x in d["settings"]]
	out += ["", f"Stations: {d['files']['stations']}", f"Role notes: {d['files']['roles']}"]
	for key, title in (("unknown", "Unknown, nothing uses them:"), ("ignored", "Ignored, they may not be set there:")):
		if d[key]:
			out += ["", title, *(f"  {x['name']}  {x['file']}:{x['line']}" for x in d[key])]
	if d["left_over"]:
		out += ["", "Left over on the main branch, .factory/ has taken their place:", *(f"  {path}" for path in d["left_over"])]
	return "\n".join(out) + "\n"


def run(factory_dir: Path, args: list[str]) -> int:
	if args[:1] == ["check"]:
		if len(args) != 2:
			raise Usage(USAGE)
		problems = check(Path(args[1]), factory_dir)
		print("".join(p + "\n" for p in problems), end="")
		return 1 if problems else 0
	names, flags = [a for a in args if not a.startswith("-")], [a for a in args if a.startswith("-")]
	if len(names) > 1 or flags not in ([], ["--json"], ["--shell"]):
		raise Usage(USAGE)
	if names:
		factory_dir = _project(names[0])
	s = context.read_settings(context.place(factory_dir))
	if flags == ["--shell"]:
		print(shell(s), end="")
		return 0
	d = as_json(s, factory_dir)
	print(json.dumps(d, ensure_ascii=False) if flags else text(d), end="\n" if flags else "")
	for p in s.problems:
		print(f"factory: {p}", file=sys.stderr)
	return 1 if s.problems else 0
