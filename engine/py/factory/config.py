"""The factory's settings: one loader for every command and script (docs/adr/0002-settings-in-three-layers.md).

Three layers, the last one that names a value wins, for that value only (the PC may not name one marked [not on the pc]):
  program  factory/defaults/config.sh, the list of all settings with each one's default, home and kind
  project  .factory/config.sh, then .factory/project.env; until .factory/ is on the main branch, the same files in factory/
  PC       <home>/projects/<name>/config.sh, in the entry whose file `path` names this repository's main checkout
The first two are read from one commit of origin/<base>, never from the checkout a command runs in, so that a pull request
can't loosen the rules it is judged by. Only a setting the main branch's list lacks comes from the checkout's list. The
addresses say where the main branch is, so they come first: from the PC, or else from factory/config.sh in the main checkout.
The environment is no layer. What a caller passes to one process (FACTORY_HOME, FACTORY_STATIONS, ...) is read with
os.environ where it is used, never through here.

The files are lines of KEY=value, read the way bash sources them, without starting bash. A value is "double quoted" (with
$NAME, ${NAME} and ${NAME:-default} expanded from the lines above and the layers below), 'single quoted' (literal) or a
bare word, optionally followed by a # comment. Anything else bash would run or expand ($(...), `...`, other ${...} forms),
and a $NAME nothing sets, is an error, not a different value.

The role notes have the same three layers in roles/<station>.md, and a run reads all of them (role_notes).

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
from zoneinfo import ZoneInfo

from . import host, stations
from .errors import Die

_LINE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)=(.*)$")
_EXPAND = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}|\$([A-Za-z_][A-Za-z0-9_]*)")
_DECLARED = re.compile(r"^(?:# ?(?=[A-Z_]+<))?([A-Z_]+(?:<[A-Z]+>)?)=(.*)$")
ADDRESSES = ("FACTORY_REPO", "FACTORY_OWNER", "FACTORY_BASE", "FACTORY_MAIN_CHECKOUT")
ONLY_ON_THE_PC = ("FACTORY_TZ",)  # with the addresses: needed before the project's files may be read
LIST = "factory/defaults/config.sh"
MOVED = ".factory/"
OLD_CONFIG = "factory/config.sh"
PROJECT_FILES = ("config.sh", "project.env")
PROGRAM_ROLES, MOVED_ROLES, OLD_ROLES = "factory/defaults/roles/", f"{MOVED}roles/", "factory/roles/"
_MARK = re.compile(r"^#\s*\[(address|project|pc|program) (text|number|durations|one-of:[^\s,\]]+)(, may be empty)?\](?: \[(not on the pc)\])?")


class ConfigError(Die):
	"""The settings cannot be used: no command uses any layer."""


class NotSetUp(ConfigError):
	"""An address is missing, so nothing says which project this is or where it lives."""


class CannotFetch(ConfigError):
	"""The main branch could not be fetched, so nobody knows whether the rules at hand are today's."""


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
	not_on_the_pc: bool = False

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
		self._settings = settings
		self.named = {s.name: s for s in settings if "<" not in s.name}
		self._patterns = [(re.compile(re.sub(r"<[A-Z]+>", "[A-Z0-9_]+", s.name)), s) for s in settings if "<" in s.name]

	@classmethod
	def read(cls, path: Path) -> "Catalog":
		try:
			data = path.read_bytes()
		except OSError as e:
			raise ConfigError(f"cannot read {path.as_posix()} ({e.strerror}): refresh factory/ with install.sh") from None
		return cls.parse(data, path.as_posix())

	@classmethod
	def parse(cls, data: bytes, file: str) -> "Catalog":
		try:
			text = data.decode("utf-8-sig")
		except UnicodeDecodeError as e:
			raise ConfigError(f"{file}: cannot be read ({e})") from None
		settings = []
		for n, line in _lines(text):
			m = _DECLARED.match(line)
			if not m:
				if line.startswith("#"):
					continue
				raise ConfigError(f"{file}:{n}: not KEY=value")
			try:
				default, comment = _value(m[2], lambda name: None)
			except BadLine as e:
				raise ConfigError(f"{file}:{n}: {e}") from None
			mark = _MARK.match(comment)
			if not mark:
				raise ConfigError(f"{file}:{n}: {m[1]} has no [home kind] in its comment")
			s = Setting(m[1], default, mark[1], mark[2], bool(mark[3]) or (not default and mark[1] != "address"), bool(mark[4]))
			if why := s.problem(default):
				raise ConfigError(f"{file}:{n}: {m[1]} {why}")
			settings.append(s)
		return cls(settings)

	def plus(self, other: "Catalog") -> "Catalog":
		"""This list, with the settings of `other` that it lacks."""
		return Catalog(self._settings + [s for s in other._settings if self.find(s.name) is None and s not in self._settings])

	def find(self, name: str) -> Setting | None:
		return self.named.get(name) or next((s for pattern, s in self._patterns if pattern.fullmatch(name)), None)


# --- the layers above it ---

@dataclass(frozen=True)
class Problem:
	file: Path | None
	line: int | None
	text: str
	name: str = ""  # the setting the line is about
	on: str = ""    # the branch `file` was read from; "" for a file on this PC

	def __str__(self) -> str:
		return "".join([f"{self.on} " if self.on else "", self.file.as_posix() if self.file else "", f":{self.line}" if self.line else "", ": " if self.file else "", self.text])


@dataclass
class Layer:
	"""One file of a layer, broken or not: what could be read, and what is wrong with the rest."""
	source: str
	file: Path
	on: str = ""        # the branch `file` was read from; "" for a file on this PC
	moved: bool = False  # a file of .factory/
	values: dict[str, tuple[str, int]] = field(default_factory=dict)  # name -> value, line
	unknown: dict[str, int] = field(default_factory=dict)             # name -> line: not in the list
	unknown_values: dict[str, str] = field(default_factory=dict)      # name -> value, of the same names
	ignored: dict[str, int] = field(default_factory=dict)             # name -> line: may not be set in this layer
	why_ignored: dict[str, str] = field(default_factory=dict)         # name -> why it is in `ignored`
	empty: dict[str, int] = field(default_factory=dict)               # name -> line: an empty value that does not count
	problems: list[Problem] = field(default_factory=list)

	def wrong(self, line: int | None, text: str, name: str = "") -> None:
		self.problems.append(Problem(self.file, line, text, name, self.on))

	def may_not_set(self, setting: Setting) -> str:
		"""Why a line for `setting` does not count in this layer; "" when it does."""
		pc = self.source == "pc"
		if setting.home == "program" and (pc or self.moved):
			return "only the program sets it"
		if pc and setting.name == "FACTORY_MAIN_CHECKOUT":
			return "the file `path` in this folder says where the main checkout is"
		if pc and setting.not_on_the_pc:
			return "it is a rule about how a pull request is judged, which only the project sets"
		if self.moved and (setting.home == "address" or setting.name in ONLY_ON_THE_PC):
			return "it belongs on the PC"
		return ""


def read_layer(source: str, path: Path, catalog: Catalog, below: dict[str, str], moved: bool = False) -> Layer:
	"""Read one file on this PC as a layer; one that is not there names nothing."""
	layer = Layer(source, path, moved=moved)
	try:
		return fill(layer, path.read_bytes(), catalog, below)
	except FileNotFoundError:
		return layer
	except OSError as e:
		layer.wrong(None, f"cannot be read ({e})")
		return layer


def _loads(zone: str) -> bool:
	try:
		ZoneInfo(zone)
	except (KeyError, ValueError, OSError):  # OSError: a folder of zones, such as "Europe"
		return False
	return True


def _zone_problem(name: str, value: str) -> str:
	"""Why the scheduler cannot use this time zone."""
	if name != "FACTORY_TZ" or _loads(value):
		return ""
	if _loads("UTC"):
		return f"must be a time zone such as Europe/Madrid, not {value!r}"
	return f"cannot be checked: this PC has no time zone data, which {value!r} needs too (on Windows run: py -3 -m pip install tzdata)"


def fill(layer: Layer, data: bytes, catalog: Catalog, below: dict[str, str]) -> Layer:
	"""Read a file's content into `layer`, over `below` (name -> value of the lower layers and files), which gets its values too."""
	lower = dict(below)
	try:
		text = data.decode("utf-8-sig")
	except UnicodeDecodeError as e:
		layer.wrong(None, f"cannot be read ({e})")
		return layer
	for n, line in _lines(text):
		if line.startswith("#"):
			continue
		m = _LINE.match(line)
		if not m:
			layer.wrong(n, f"not KEY=value: {line}")
			continue
		name = m[1]
		try:
			value, _ = _value(m[2], below.get)
		except BadLine as e:
			layer.wrong(n, f"{name}: {e}", name)
			continue
		setting = catalog.find(name)
		if setting is None:
			layer.unknown[name], layer.unknown_values[name] = n, value
			below[name] = value  # a helper that a later line may use, as in bash
			continue
		if why := layer.may_not_set(setting):
			layer.ignored[name], layer.why_ignored[name] = n, why
			continue
		if not value and not setting.may_be_empty:  # as if this file did not name it, whatever an earlier line says
			layer.values.pop(name, None)
			layer.empty[name] = n
			below[name] = lower.get(name, "")
			continue
		if why := setting.problem(value) or _zone_problem(name, value):
			layer.wrong(n, f"{name} {why}", name)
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
	addresses: dict[str, Value]
	commit: str  # the commit of origin/<base> the project's files and the list come from; "" when it could not be read
	layers: list[Layer]  # above the program, lowest first
	left_over: list[str]  # the old files still on the main branch beside .factory/: nothing reads them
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
		return out | {name: self.addresses.get(name, Value("", "program", self.program, None)) for name in ADDRESSES}

	def config(self) -> "Config":
		if self.problems:
			raise ConfigError("the settings cannot be used: " + "; ".join(map(str, self.problems)))
		cfg = Config({name: v.text for name, v in self.values().items()}, self.catalog,
			{name: value for layer in self.layers for name, value in layer.unknown_values.items()})
		if "FACTORY_BASE" not in self.addresses:  # without it nothing says where the project's rules are
			cfg.require_addresses()
		return cfg


def read_addresses(checkout: Path, entry: Path | None, own: Path | None = None) -> tuple[dict[str, Value], list[Problem]]:
	"""Where the project is, which has to be known before any of its files on the main branch can be read: from the PC's entry,
	and what that lacks from factory/config.sh in the main checkout, never in the workspace a command runs in. `own`: read this
	file in place of the entry's config.sh."""
	below: dict[str, str] = {}
	addresses, layers = Catalog([Setting(name, "", "address", "text", False) for name in ADDRESSES]), []
	layers.append(read_layer("main checkout", checkout / OLD_CONFIG, addresses, below))
	if entry:
		layers.append(read_layer("pc", own or entry / "config.sh", addresses, below))
	found = {name: Value(text, x.source, x.file, line) for x in layers for name, (text, line) in x.values.items()}
	if entry:
		found["FACTORY_MAIN_CHECKOUT"] = Value(path_of(entry), "pc", entry / "path", None)
	# The other lines of these files are judged with their own layer, or, in the main checkout, on the main branch.
	return found, [p for x in layers for p in x.problems if p.line is None or (p.name in ADDRESSES and p.name not in found)]


def project_layers(files: Mapping[str, bytes], on: str, catalog: Catalog, below: dict[str, str]) -> list[Layer]:
	"""The project's files among `files` (path -> content in one commit): .factory/, or the old ones where there is none."""
	moved = any(path.startswith(MOVED) for path in files)
	paths = [f"{MOVED if moved else 'factory/'}{name}" for name in PROJECT_FILES]
	return [fill(Layer("project", Path(path), on, moved), files[path], catalog, below) for path in paths if path in files]


def files_in(repo: Path, commit: str) -> dict[str, bytes]:
	"""The list and the project's files in `commit`. GitError when git cannot tell."""
	return host.read_files(repo, commit, LIST, MOVED, *(f"factory/{name}" for name in PROJECT_FILES))


def _main_branch(repo: Path, base: str, fetch: bool, limit: float | None) -> tuple[str, dict[str, bytes], list[Problem]]:
	"""(the commit, its files_in, what went wrong) for origin/<base>, as the last fetch left it or as fetched now."""
	if fetch:
		try:
			commit = host.fetch_base(repo, base, limit)
		except host.GitError as e:
			raise CannotFetch(f"could not fetch origin/{base}, where the project's rules are: {e}") from e
	try:
		if not fetch:
			commit = host.git(repo, "rev-parse", "--verify", f"refs/remotes/origin/{base}^{{commit}}", check=True).stdout.strip()
		return commit, files_in(repo, commit), []
	except host.GitError as e:
		return "", {}, [Problem(None, None, f"could not read the project's rules on origin/{base} (a branch never pushed or fetched here has to be, once): {e}")]


def read(factory_dir: Path, common: Path, fetch: bool = False, limit: float | None = None) -> Settings:
	"""The settings of the project whose installed factory/ is `factory_dir` and whose git common directory is `common`.
	`fetch`: fetch the main branch first, for at most `limit` seconds, and raise CannotFetch when that fails."""
	repo = factory_dir.parent
	checkout = checkout_folder(repo, common)
	entries = entries_for(checkout)
	entry = entries[0] if entries else None
	addresses, problems = read_addresses(checkout, entry)
	if len(entries) > 1:
		problems.append(Problem(None, None, f"two entries for {checkout.as_posix()}: {' and '.join(e.as_posix() for e in entries)}"))
	files: dict[str, bytes] = {}
	commit, on = "", ""
	if base := addresses.get("FACTORY_BASE"):
		on = f"origin/{base.text}"
		commit, files, wrong = _main_branch(repo, base.text, fetch, limit)
		problems += wrong
	return combine(factory_dir, checkout, entry, addresses, commit, on, files, problems)


def combine(factory_dir: Path, checkout: Path, entry: Path | None, addresses: dict[str, Value], commit: str, on: str,
		files: Mapping[str, bytes], problems: list[Problem]) -> Settings:
	"""The layers over each other: the program's list and the project's among `files` (the branch `on` at `commit`), then `entry`."""
	program = factory_dir / "defaults" / "config.sh"
	if LIST in files:
		catalog = Catalog.parse(files[LIST], f"{on} {LIST}")
		if program.is_file():
			catalog = catalog.plus(Catalog.read(program))
	else:
		catalog = Catalog.read(program)
	where = {name: v.text for name, v in addresses.items()}
	below = {name: s.default for name, s in catalog.named.items()} | where
	layers = project_layers(files, on, catalog, below)
	old = (checkout / OLD_CONFIG).is_file()
	if commit and not files.keys() - {LIST} and (old or not files):  # an install nobody has committed yet: the owner is still setting it up in the main checkout
		layers = [read_layer("main checkout", checkout / ("factory" if old else MOVED) / name, catalog, below, not old) for name in PROJECT_FILES]
	below.update(where)  # the old files name addresses too
	if entry:
		layers.append(read_layer("pc", entry / "config.sh", catalog, below))
	problems = problems + [p for layer in layers for p in layer.problems]
	moved = any(path.startswith(MOVED) for path in files)
	left_over = [path for path in files if moved and not path.startswith(MOVED) and path != LIST]
	table, program_table = factory_dir / "stations.tsv", program.parent / "stations.tsv"
	if entry and os.path.lexists(entry / "stations.tsv"):
		table = entry / "stations.tsv"
		problems += table_problems(table, program_table, may_be_empty=False)
	return Settings(catalog, program, checkout, entry, addresses, commit, layers, left_over, list(dict.fromkeys(problems)), table, program_table)


@dataclass(frozen=True)
class RoleNote:
	station: str
	source: str
	file: Path
	text: str


def role_notes(s: Settings, station: str = "") -> tuple[list[RoleNote], list[str]]:
	"""(the notes in the order of the layers, the old ones that .factory/ has replaced), of one station or of all. The program's
	and the project's come from the commit the settings do. Until .factory/ is there, factory/roles/ takes the place of both; a
	project with neither has no notes of its own. Only the notes asked for are decoded, so that a broken one stops no other station."""
	def wanted(p: Path) -> bool:
		return p.suffix == ".md" and station in ("", p.stem)
	try:
		files = host.read_files(s.checkout, s.commit, PROGRAM_ROLES, MOVED, OLD_ROLES) if s.commit else {}
	except host.GitError as e:
		raise ConfigError(f"could not read the role notes on the main branch: {e}") from e
	moved = any(path.startswith(MOVED) for path in files)
	old = not moved and any(path.startswith(OLD_ROLES) for path in files)
	folders = [("project", OLD_ROLES)] if old else [("program", PROGRAM_ROLES), ("project", MOVED_ROLES)]
	found = [(source, Path(path), data) for source, folder in folders for path, data in files.items() if path.startswith(folder) and wanted(Path(path))]
	if s.entry:
		try:
			found += [("pc", p, p.read_bytes()) for p in sorted((s.entry / "roles").iterdir()) if wanted(p)]
		except FileNotFoundError:
			pass
		except OSError as e:
			raise ConfigError(f"cannot read the role notes of this PC: {e}") from None
	return [RoleNote(file.stem, source, file, _note(file, data)) for source, file, data in found], [path for path in files if moved and path.startswith(OLD_ROLES)]


def _note(file: Path, data: bytes) -> str:
	try:
		return data.decode("utf-8-sig").replace("\r\n", "\n")
	except UnicodeDecodeError as e:
		raise ConfigError(f"{file.as_posix()}: cannot be read ({e})") from None


def check_commit(repo: Path, commit: str, catalog: Catalog) -> list[str]:
	"""What would be broken once `commit` is on the main branch: its list (`catalog` when it has none), its project files and
	the notes in .factory/roles/. In .factory/ a name that is not in the list, or that may not be set there, is refused too; the old
	files may still hold names that an update retired, and addresses."""
	files = files_in(repo, commit)
	try:
		catalog = Catalog.parse(files[LIST], LIST) if LIST in files else catalog
		for path in files:
			if path.startswith(MOVED_ROLES) and path.endswith(".md"):
				_note(Path(path), files[path])
	except ConfigError as e:
		return [str(e)]
	layers = project_layers(files, "", catalog, {name: s.default for name, s in catalog.named.items()})
	found = [str(p) for layer in layers for p in layer.problems]
	for layer in layers:
		if layer.moved:
			found += [f"{layer.file.as_posix()}:{n}: {name} is not a setting" for name, n in layer.unknown.items()]
			found += [f"{layer.file.as_posix()}:{n}: {name} does not count here: {layer.why_ignored[name]}; remove the line" for name, n in layer.ignored.items()]
	return found


class Config:
	"""What a command asks for a setting. Every name must be in the program's list, which also holds the only defaults."""

	def __init__(self, values: Mapping[str, str], catalog: Catalog, unknown: Mapping[str, str] | None = None):
		self._values = dict(values)
		self.catalog = catalog
		self._unknown = dict(unknown or {})

	def get(self, name: str) -> str:
		setting = self.catalog.find(name)
		if setting is None:
			raise LookupError(f"{name} is not in the program's list of settings (config.sh of the line)")
		value = self._values.get(name, setting.default)
		if setting.home == "address" and not value:
			raise NotSetUp(self._not_set_up([name]))
		return value

	def retired(self, name: str) -> str:
		"""What the files still give a name that this version took off the list; "" when none does. Until the update is on the
		main branch, the list there still has the name."""
		return self._unknown.get(name) or self._values.get(name, "")

	def int(self, name: str) -> int:
		return int(self.get(name))

	def missing(self) -> list[str]:
		return [name for name, s in self.catalog.named.items() if s.home == "address" and not self._values.get(name, s.default)]

	def require_addresses(self) -> None:
		if missing := self.missing():
			raise NotSetUp(self._not_set_up(missing))

	@staticmethod
	def _not_set_up(names: list[str]) -> str:
		return f"not set up on this PC: no value for {', '.join(names)} (run `factory/bin/factory settings init`; a project that has its folder in {(home() / 'projects').as_posix()} gets it in the config.sh there)"
