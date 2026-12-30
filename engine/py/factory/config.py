"""The factory's settings: one loader for every command and script (docs/adr/0002-settings-in-three-layers.md).

Three layers, the last one that names a value wins, for that value only:
  program  factory/defaults/config.sh, the list of all settings with each one's default, home and kind
  project  factory/config.sh, then factory/project.env
  PC       <home>/projects/<name>/config.sh, in the entry whose file `path` names this repository's main checkout
The environment is no layer. What a caller passes to one process (FACTORY_HOME, FACTORY_STATIONS, ...) is read with
os.environ where it is used, never through here.

The files are lines of KEY=value, read the way bash sources them, without starting bash. A value is "double quoted" (with
$NAME, ${NAME} and ${NAME:-default} expanded from the lines above and the layers below), 'single quoted' (literal) or a
bare word, optionally followed by a # comment. Anything else bash would run or expand ($(...), `...`, other ${...} forms),
and a $NAME nothing sets, is an error, not a different value.

The station table has no project layer: the PC's entry may hold a `stations.tsv`, which then lists the stations that run
(stations.py). Without one, factory/stations.tsv does.
"""
from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterator, Mapping

from . import host, stations
from .errors import Die

_LINE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)=(.*)$")
_EXPAND = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}|\$([A-Za-z_][A-Za-z0-9_]*)")
_DECLARED = re.compile(r"^(?:# ?(?=[A-Z_]+<))?([A-Z_]+(?:<[A-Z]+>)?)=(.*)$")
_MARK = re.compile(r"^#\s*\[(address|project|pc|program) (text|number|durations|one-of:[^\s,\]]+)(, may be empty)?\]")


class ConfigError(Die):
	"""The settings cannot be used: no command uses any layer."""


class NotSetUp(ConfigError):
	"""An address is missing, so nothing says which project this is or where it lives."""


class BadLine(ValueError):
	pass


# --- one line ---

def _value(rest: str, lookup: Callable[[str], "str | None"]) -> tuple[str, str]:
	def one(m: re.Match) -> str:
		name = m.group(1) or m.group(3)
		got = lookup(name)
		if m.group(2) is not None:
			return got or expand(m.group(2))
		if got is None:
			raise BadLine(f"${name} is set by no layer (the environment is not read; put a command in single quotes)")
		return got

	def expand(s: str) -> str:
		left = _EXPAND.sub("", s)
		if "$(" in left or "${" in left or "`" in left:
			raise BadLine("command or expansion this reader cannot run")
		return _EXPAND.sub(one, s)

	if rest[:1] in ('"', "'"):
		end = rest.find(rest[0], 1)
		if end < 0:
			raise BadLine(f"no closing {'double' if rest[0] == chr(34) else 'single'} quote")
		value, tail = rest[1:end], rest[end + 1:].strip()
		if rest[0] == '"':
			value = expand(value)
	else:
		word = re.split(r"[\s#]", rest, maxsplit=1)[0]
		value, tail = expand(word), rest[len(word):].strip()
	if tail and not tail.startswith("#"):
		raise BadLine("unexpected text after the value")
	return value, tail


def _lines(text: str) -> Iterator[tuple[int, str]]:
	for n, raw in enumerate(text.splitlines(), 1):
		if line := raw.strip():
			yield n, line


# --- the program's list ---

@dataclass(frozen=True)
class Setting:
	name: str
	default: str
	home: str
	kind: str
	may_be_empty: bool

	def problem(self, value: str) -> str:
		"""Why `value` is not of this setting's kind; "" when it is."""
		if self.kind == "number" and not re.fullmatch(r"-?\d+", value):
			return f"must be a number, not {value!r}"
		if self.kind == "durations" and not all(re.fullmatch(r"[^=]+=\d+", word) for word in value.split()):
			return f"must be <name>=<minutes> words, not {value!r}"
		if self.kind.startswith("one-of:"):
			allowed = self.kind.removeprefix("one-of:").split("|")
			if value not in allowed:
				return f"must be {' or '.join(allowed)}, not {value!r}"
		return ""


class Catalog:
	"""The program's config.sh: every setting there is."""

	def __init__(self, settings: list[Setting]):
		self.named = {s.name: s for s in settings if "<" not in s.name}
		self._patterns = [(re.compile(re.sub(r"<[A-Z]+>", "[A-Z0-9_]+", s.name)), s) for s in settings if "<" in s.name]

	@classmethod
	def read(cls, path: Path) -> "Catalog":
		try:
			text = path.read_text(encoding="utf-8")
		except OSError as e:
			raise ConfigError(f"cannot read {path.as_posix()} ({e.strerror}): refresh factory/ with install.sh") from None
		settings = []
		for n, line in _lines(text):
			m = _DECLARED.match(line)
			if not m:
				if line.startswith("#"):
					continue
				raise ConfigError(f"{path.as_posix()}:{n}: not KEY=value")
			try:
				default, comment = _value(m[2], lambda name: None)
			except BadLine as e:
				raise ConfigError(f"{path.as_posix()}:{n}: {e}") from None
			mark = _MARK.match(comment)
			if not mark:
				raise ConfigError(f"{path.as_posix()}:{n}: {m[1]} has no [home kind] in its comment")
			s = Setting(m[1], default, mark[1], mark[2], bool(mark[3]) or (not default and mark[1] != "address"))
			if why := s.problem(default):
				raise ConfigError(f"{path.as_posix()}:{n}: {m[1]} {why}")
			settings.append(s)
		return cls(settings)

	def find(self, name: str) -> Setting | None:
		return self.named.get(name) or next((s for pattern, s in self._patterns if pattern.fullmatch(name)), None)


# --- the layers above it ---

@dataclass(frozen=True)
class Problem:
	file: Path | None
	line: int | None
	text: str

	def __str__(self) -> str:
		return "".join([self.file.as_posix() if self.file else "", f":{self.line}" if self.line else "", ": " if self.file else "", self.text])


@dataclass
class Layer:
	"""One file of a layer, broken or not: what could be read, and what is wrong with the rest."""
	source: str
	file: Path
	values: dict[str, tuple[str, int]] = field(default_factory=dict)  # name -> value, line
	unknown: dict[str, int] = field(default_factory=dict)             # name -> line: not in the list
	ignored: dict[str, int] = field(default_factory=dict)             # name -> line: may not be set in this layer
	problems: list[Problem] = field(default_factory=list)


def read_layer(source: str, path: Path, catalog: Catalog, below: dict[str, str]) -> Layer:
	"""Read one file over `below` (name -> value of the lower layers and files), which gets its values too."""
	layer, lower = Layer(source, path), dict(below)
	try:
		text = path.read_text(encoding="utf-8-sig")
	except FileNotFoundError:
		return layer
	except (OSError, UnicodeDecodeError) as e:
		layer.problems.append(Problem(path, None, f"cannot be read ({e})"))
		return layer
	for n, line in _lines(text):
		if line.startswith("#"):
			continue
		m = _LINE.match(line)
		if not m:
			layer.problems.append(Problem(path, n, f"not KEY=value: {line}"))
			continue
		name = m[1]
		try:
			value, _ = _value(m[2], below.get)
		except BadLine as e:
			layer.problems.append(Problem(path, n, f"{name}: {e}"))
			continue
		setting = catalog.find(name)
		if setting is None:
			layer.unknown[name] = n
			below[name] = value  # a helper that a later line may use, as in bash
			continue
		if source == "pc" and (setting.home == "program" or name == "FACTORY_MAIN_CHECKOUT"):
			layer.ignored[name] = n
			continue
		if not value and not setting.may_be_empty:  # as if this file did not name it, whatever an earlier line says
			layer.values.pop(name, None)
			below[name] = lower.get(name, "")
			continue
		if why := setting.problem(value):
			layer.problems.append(Problem(path, n, f"{name} {why}"))
			continue
		layer.values[name] = (value, n)
		below[name] = value
	return layer


# --- the owner's folder ---

def home() -> Path:
	"""The owner's folder: FACTORY_HOME, or ~/.orca-bot-factory."""
	return Path(os.environ.get("FACTORY_HOME") or Path.home() / ".orca-bot-factory")


def checkout_folder(repo_root: Path, common: Path) -> Path:
	"""The main checkout's folder, which every worktree of the repository shares. ConfigError in a submodule or a bare repository."""
	if common.name != ".git":
		raise ConfigError(f"{repo_root.as_posix()} is a submodule, or its git folder is bare or lies elsewhere ({common.as_posix()}): "
			"the factory is not checked there, so it does not run")
	if not (repo_root / ".git").is_dir():  # a worktree: its main checkout may still be a bare repository named .git
		bare = subprocess.run(["git", f"--git-dir={common}", "rev-parse", "--is-bare-repository"], capture_output=True, text=True,
			check=False)  # a failure prints no "false" and is refused below
		if bare.stdout.strip() != "false":
			raise ConfigError(f"{common.as_posix()} is a bare repository: the factory is not checked there, so it does not run")
	return common.parent


def path_of(entry: Path) -> str:
	"""The checkout folder an entry names. OSError or ValueError when its file `path` cannot be read."""
	return host.native_path((entry / "path").read_text(encoding="utf-8-sig").strip())


def entries_for(checkout: Path) -> list[Path]:
	"""The entries whose `path` is this checkout. One that cannot be read, or names a folder that is gone, is another
	project's trouble and matches nothing."""
	found = []
	for p in sorted(home().glob("projects/*/path")):
		try:
			if os.path.samefile(path_of(p.parent), checkout):
				found.append(p.parent)
		except (OSError, ValueError):
			continue
	return found


# --- the station table ---

def table_problems(path: Path, program: Path, may_be_empty: bool = True) -> list[Problem]:
	try:
		table = stations.read(path, program)
		if not may_be_empty and not (table.rows or table.dropped or table.unreadable):
			return [Problem(path, None, "lists no station (a save cut short?); to stop the factory use `factory pause`")]
		return [Problem(path, n, why) for n, why in stations.problems(table)]
	except (OSError, ValueError) as e:
		return [Problem(path, None, f"cannot be read ({e})")]


# --- all of it together ---

@dataclass(frozen=True)
class Value:
	text: str
	source: str
	file: Path
	line: int | None


@dataclass
class Settings:
	"""Everything the layers say, broken or not. Commands use config(), which refuses anything broken."""
	catalog: Catalog
	program: Path
	checkout: Path
	entry: Path | None
	layers: list[Layer]  # above the program, lowest first
	problems: list[Problem]
	stations: Path          # the station table that counts
	program_stations: Path  # the program's own, where its `=` cells look

	@property
	def own_stations(self) -> bool:
		return self.entry is not None and self.stations.parent == self.entry

	def values(self) -> dict[str, Value]:
		out = {name: Value(s.default, "program", self.program, None) for name, s in self.catalog.named.items()}
		for layer in self.layers:
			out.update({name: Value(text, layer.source, layer.file, line) for name, (text, line) in layer.values.items()})
		if self.entry:
			out["FACTORY_MAIN_CHECKOUT"] = Value(path_of(self.entry), "pc", self.entry / "path", None)
		return out

	def config(self) -> "Config":
		if self.problems:
			raise ConfigError("the settings cannot be used: " + "; ".join(map(str, self.problems)))
		return Config({name: v.text for name, v in self.values().items()}, self.catalog)


def read(factory_dir: Path, common: Path) -> Settings:
	"""The settings of the project whose installed factory/ is `factory_dir` and whose git common directory is `common`."""
	program = factory_dir / "defaults" / "config.sh"
	catalog = Catalog.read(program)
	checkout = checkout_folder(factory_dir.parent, common)
	entries = entries_for(checkout)
	entry = entries[0] if entries else None
	below = {name: s.default for name, s in catalog.named.items()}
	layers = [read_layer("project", factory_dir / name, catalog, below) for name in ("config.sh", "project.env")]
	if entry:
		below["FACTORY_MAIN_CHECKOUT"] = path_of(entry)
		layers.append(read_layer("pc", entry / "config.sh", catalog, below))
	problems = [p for layer in layers for p in layer.problems]
	if len(entries) > 1:
		problems.append(Problem(None, None, f"two entries for {checkout.as_posix()}: {' and '.join(e.as_posix() for e in entries)}"))
	table, program_table = factory_dir / "stations.tsv", program.parent / "stations.tsv"
	if entry and os.path.lexists(entry / "stations.tsv"):
		table = entry / "stations.tsv"
		problems += table_problems(table, program_table, may_be_empty=False)
	return Settings(catalog, program, checkout, entry, layers, problems, table, program_table)


class Config:
	"""What a command asks for a setting. Every name must be in the program's list, which also holds the only defaults."""

	def __init__(self, values: Mapping[str, str], catalog: Catalog):
		self._values = dict(values)
		self._catalog = catalog

	def get(self, name: str) -> str:
		setting = self._catalog.find(name)
		if setting is None:
			raise LookupError(f"{name} is not in the program's list of settings (config.sh of the line)")
		value = self._values.get(name, setting.default)
		if setting.home == "address" and not value:
			raise NotSetUp(self._not_set_up([name]))
		return value

	def int(self, name: str) -> int:
		return int(self.get(name))

	def missing(self) -> list[str]:
		return [name for name, s in self._catalog.named.items() if s.home == "address" and not self._values.get(name, s.default)]

	def require_addresses(self) -> None:
		if missing := self.missing():
			raise NotSetUp(self._not_set_up(missing))

	@staticmethod
	def _not_set_up(names: list[str]) -> str:
		return f"not set up on this PC: no value for {', '.join(names)} (set it in factory/config.sh, or in this project's folder in {(home() / 'projects').as_posix()})"
