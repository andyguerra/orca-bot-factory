"""factory settings: every setting and every cell of the station table with the layer it comes from, the files of role notes,
the settings as shell lines, and a check of one file.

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

from . import config, context, stations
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


def _table(s: config.Settings) -> dict:
	try:
		table = stations.read(s.stations, s.program_stations)
	except (OSError, ValueError):  # among the problems
		table = stations.Table([], [], [])
	own = "pc" if s.own_stations else "project"

	def cell(r: stations.Row, column: str, value: str) -> dict:
		if column in r.program:
			return {"value": value, "source": "program", "file": s.program_stations.as_posix(), "line": r.program[column]}
		return {"value": value, "source": own, "file": s.stations.as_posix(), "line": r.line}
	return {"stations": [{c: cell(r, c, v) for c, v in zip(stations.COLUMNS, r.cells)} for r in table.rows],
		"dropped": [{"key": d.key, "file": s.stations.as_posix(), "line": d.line, "problem": d.why} for d in table.dropped]}


def as_json(s: config.Settings, notes: list[config.RoleNote], old_notes: list[str]) -> dict:
	def where(names: str) -> list[dict]:
		return [{"name": name, "file": layer.file.as_posix(), "line": n} for layer in s.layers for name, n in getattr(layer, names).items()]
	listed = [{"name": name, "value": v.text, "source": v.source, "file": v.file.as_posix(), "line": v.line,
		"home": setting.home, "kind": setting.kind} for name, v in s.values().items() if (setting := s.catalog.find(name))]
	return {"schema": SCHEMA, "checkout": s.checkout.as_posix(), "entry": s.entry.as_posix() if s.entry else None, "commit": s.commit or None,
		"files": {"program": s.program.as_posix(), "project": [x.file.as_posix() for x in s.layers if x.source != "pc"],
<<<<<<< HEAD
			"pc": (s.entry / "config.sh").as_posix() if s.entry else None, "stations": s.stations.as_posix(),
			"roles": (factory_dir / "roles").as_posix()},
		"settings": listed, **_table(s), "unknown": where("unknown"), "ignored": where("ignored"), "left_over": s.left_over,
		"problems": [{"file": p.file.as_posix() if p.file else None, "line": p.line, "problem": p.text, "on": p.on or None} for p in _problems(s)]}
=======
			"pc": (s.entry / "config.sh").as_posix() if s.entry else None, "stations": s.stations.as_posix()},
		"settings": listed, **_table(s), "roles": [{"station": n.station, "source": n.source, "file": n.file.as_posix()} for n in notes],
		"unknown": where("unknown"), "ignored": where("ignored"), "left_over": s.left_over + old_notes,
		"problems": [{"file": p.file.as_posix() if p.file else None, "line": p.line, "problem": p.text} for p in _problems(s)]}
>>>>>>> origin/main


def _problems(s: config.Settings) -> list[config.Problem]:
	"""Also those of factory/stations.tsv, which stop only the commands that need the table."""
	return s.problems + ([] if s.own_stations else config.table_problems(s.stations, s.program_stations))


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
	out += ["", "Role notes:", *(f"  {x['station']}  [{x['source']} {x['file']}]" for x in d["roles"])]
	out += ["", f"Stations: {d['files']['stations']}"]
	for row in d["stations"]:
		cells = [f"{c} {x['value'] or '-'} [{x['source']}]" for c, x in row.items() if c != "key"]
		out.append(f"  {row['key']['value']} (line {row['key']['line']}): {' · '.join(cells)}")
	out += [f"  line {x['line']}: {x['problem']}" for x in d["dropped"]]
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
	notes: list[config.RoleNote] = []
	old_notes: list[str] = []
	try:
		notes, old_notes = config.role_notes(s)
	except config.ConfigError as e:
		s.problems.append(config.Problem(None, None, str(e)))
	d = as_json(s, notes, old_notes)
	print(json.dumps(d, ensure_ascii=False) if flags else text(d), end="\n" if flags else "")
	found = _problems(s)
	for p in found:
		print(f"factory: {p}", file=sys.stderr)
	return 1 if found else 0
