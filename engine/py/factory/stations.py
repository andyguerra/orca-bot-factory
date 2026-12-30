"""The station table, the cron slots it implies, and the prompt of a station's run.

The table is the PC's own `stations.tsv` (config.py says where), else factory/stations.tsv.

One row per station, ten TAB-separated columns (an empty cell is "-"):
key, bot, name, chain, effort, cron, grace, precheck, section, task. The scheduler (tick.py) and setup-bots read it here.
The effort cell is one effort, or one followed by `<word>:<effort>` pairs (`medium,rework:high`, #155): a run whose
precheck prints that word gets that effort; any other run, and setup-bots, get the first value.
In name, grace, precheck, section and task a cell may be `=`: the value the program's table (factory/defaults/stations.tsv)
has for that key, so a renamed command needs no edit. Bot, models, effort and hours are the owner's and are written out.
"""
from __future__ import annotations

import datetime
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Mapping

from . import host

LAUNCHER = "factory.cmd" if host.WINDOWS else "factory"  # what a run types: Codex on Windows runs PowerShell, which cannot run `factory`


COLUMNS = ("key", "bot", "name", "chain", "effort", "cron", "grace", "precheck", "section", "task")
FOLLOWS = frozenset(("name", "grace", "precheck", "section", "task"))  # the columns where a cell may be `=`
SCRIPT = "script"  # the chain `script:-`: no model; the task column is the `factory` command that does the whole job (#163)


@dataclass(frozen=True)
class Link:
	"""One model of a station's fallback chain: `label:model`. The labels fable and codex are checked for limits."""
	label: str
	model: str


@dataclass(frozen=True)
class Station:
	key: str
	bot: str
	name: str
	chain: tuple[Link, ...]
	effort: str  # the first value of the effort cell
	cron: str
	grace: int  # minutes a missed slot may still be dispatched
	precheck: tuple[str, ...]  # a script in factory/bin, or `factory <command>`, with its arguments; empty = always work
	section: str
	task: str  # "" = none
	effort_when: tuple[tuple[str, str], ...] = ()  # (word, effort) from the effort cell's `<word>:<effort>` pairs

	def effort_for(self, report: str) -> str:
		"""The run's effort: the pair whose word the precheck printed as a whole line, else the first value."""
		lines = report.splitlines()
		return next((e for w, e in self.effort_when if w in lines), self.effort)

	@property
	def script(self) -> bool:
		return self.chain[0].label == SCRIPT


@dataclass(frozen=True)
class Row:
	line: int
	cells: tuple[str, ...]        # one per column, each `=` replaced by the program's value
	program: Mapping[str, int]    # the columns that were `=` -> the line of the program's table
	station: Station


@dataclass(frozen=True)
class Dropped:
	"""A row with `=` whose key the program's table does not have: its station does not start, the others do."""
	line: int
	key: str

	@property
	def why(self) -> str:
		return f"station {self.key} does not start: it has a `=` cell, and the program's table has no station {self.key}"


@dataclass(frozen=True)
class Table:
	rows: list[Row]
	dropped: list[Dropped]
	unreadable: list[tuple[int, str]]  # line, what is wrong

	@property
	def stations(self) -> list[Station]:
		return [r.station for r in self.rows]


def _dash(s: str) -> str:
	return "" if s in ("", "-") else s


def _rows(path: Path):
	"""(line number, text) of each station row: blank lines and # comments skipped."""
	for n, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
		if line.strip() and not line.startswith("#"):
			yield n, line


def _effort(key: str, cell: str) -> tuple[str, tuple[tuple[str, str], ...]]:
	"""`medium,rework:high` -> ("medium", (("rework", "high"),)); ValueError names what is wrong."""
	first, *rest = cell.split(",")
	pairs = [p.split(":") for p in rest]
	if not first or ":" in first or any(len(p) != 2 or not all(p) for p in pairs) or any(c.isspace() for c in cell):
		raise ValueError(f"station {key} effort {cell!r} is not <effort> or <effort>,<word>:<effort>,...")
	words = [w for w, _ in pairs]
	twice = next((w for w in words if words.count(w) > 1), None)
	if twice:
		raise ValueError(f"station {key} effort {cell!r} names {twice} twice")
	return first, tuple((w, e) for w, e in pairs)


def _cells(line: str) -> list[str]:
	f = line.split("\t")
	if len(f) < 6:
		raise ValueError(f"a station row needs at least 6 TAB-separated columns: {line!r}")
	return (f + [""] * (len(COLUMNS) - len(f)))[:len(COLUMNS)]


def _program_rows(path: Path) -> dict[str, tuple[int, list[str]]]:
	try:
		return {(f := _cells(line))[0]: (n, f) for n, line in _rows(path)}
	except (OSError, ValueError) as e:
		raise ValueError(f"a cell is `=`, but the program's table cannot be read ({e}): refresh factory/ with install.sh") from None


def _follow(f: list[str], program: Path) -> tuple[list[str], dict[str, int]] | None:
	"""The cells with each `=` replaced, and where those come from; None when the program's table has no such key."""
	follows = [c for c, cell in zip(COLUMNS, f) if cell.strip() == "="]
	if not follows:
		return f, {}
	if own := [c for c in follows if c not in FOLLOWS]:
		raise ValueError(f"station {f[0]} {own[0]} may not be `=`: write its value")
	found = _program_rows(program).get(f[0])
	if found is None:
		return None
	n, theirs = found
	return [t if c in follows else cell for c, cell, t in zip(COLUMNS, f, theirs)], dict.fromkeys(follows, n)


def _station(f: list[str]) -> Station:
	"""One row's cells; ValueError says what is wrong with them."""
	chain = tuple(Link(*p.split(":", 1)) if ":" in p else Link(p, p) for p in f[3].split(",") if p)
	if not chain:
		raise ValueError(f"station {f[0]} has an empty model chain")
	if any(c.label == SCRIPT for c in chain) and chain != (Link(SCRIPT, "-"),):
		raise ValueError(f"station {f[0]} chain {f[3]!r}: a script station's chain is exactly script:-")
	try:
		grace = int(f[6])
	except ValueError:
		raise ValueError(f"station {f[0]} grace is not a number: {f[6]!r}") from None
	effort, when = _effort(f[0], f[4])
	return Station(f[0], f[1], f[2], chain, effort, f[5], grace, tuple(_dash(f[7]).split()), f[8], _dash(f[9]), when)


def read(path: Path, program: Path) -> Table:
	"""The table in file order, its bad rows apart. `program` is the program's table, read only when a cell is `=`. OSError or
	ValueError when the file itself cannot be read."""
	table = Table([], [], [])
	for n, line in _rows(path):
		try:
			f = _cells(line)
			followed = _follow(f, program)
			if followed is None:
				table.dropped.append(Dropped(n, f[0]))
			else:
				table.rows.append(Row(n, tuple(followed[0]), followed[1], _station(followed[0])))
		except ValueError as e:
			table.unreadable.append((n, str(e)))
	return table


def load(path: Path, program: Path) -> Table:
	"""The table to work with. A row that cannot be read raises ValueError naming the line."""
	table = read(path, program)
	for n, why in table.unreadable:
		raise ValueError(f"{path.name}:{n}: {why}")
	return table


def problems(table: Table) -> list[tuple[int, str]]:
	"""(line, problem) of each row that cannot be read, repeats a key or has no valid schedule."""
	out = list(table.unreadable)
	keys: set[str] = set()
	for r in table.rows:
		st = r.station
		if st.key in keys:
			out.append((r.line, f"key {st.key} is used twice"))
		keys.add(st.key)
		if not _cron_ok(st.cron):
			out.append((r.line, f"station {st.key} schedule {st.cron!r} is not a 5-field cron expression"))
	return sorted(out, key=lambda p: p[0])


def check(path: Path, program: Path, known_precheck: Callable[[tuple[str, ...]], bool],
		known_command: Callable[[str], bool]) -> list[str]:
	"""Every problem of the table, one `line N: problem` each; [] when the scheduler and setup-bots can use all of it."""
	table = read(path, program)
	out = problems(table) + [(d.line, d.why) for d in table.dropped]
	for r in table.rows:
		st = r.station
		if st.precheck and not known_precheck(st.precheck):
			out.append((r.line, f"station {st.key} precheck {' '.join(st.precheck)!r} is neither a script in factory/bin nor a factory command"))
		if st.script and not known_command(st.task.partition(" ")[0]):
			out.append((r.line, f"station {st.key} task {st.task!r} is not a factory command, which a script station runs"))
	return [f"line {n}: {why}" for n, why in sorted(out, key=lambda p: p[0])]


def _field(s: str, lo: int, hi: int) -> set[int]:
	out: set[int] = set()
	for part in s.split(","):
		rng, _, step = part.partition("/")
		if rng == "*":
			a, b = lo, hi
		elif "-" in rng:
			a, b = map(int, rng.split("-"))
		else:
			a = int(rng)
			b = hi if step else a
		out.update(range(a, b + 1, int(step or 1)))
	return out


_CRON = ((0, 59), (0, 23), (1, 31), (1, 12), (0, 7))


def _cron_ok(cron: str) -> bool:
	c = cron.split()
	try:
		return len(c) == 5 and all(set() < _field(f, lo, hi) <= set(range(lo, hi + 1)) for f, (lo, hi) in zip(c, _CRON))
	except ValueError:
		return False


def latest_slot(cron: str, now: int, tz: datetime.tzinfo) -> int | None:
	"""Epoch of the latest cron time at or before `now` in `tz`, searching back 8 days; None when there is none."""
	c = cron.split()
	mi, hr, dom, mon, dow = _field(c[0], 0, 59), _field(c[1], 0, 23), _field(c[2], 1, 31), _field(c[3], 1, 12), _field(c[4], 0, 7)
	if 7 in dow:
		dow.add(0)
	t = datetime.datetime.fromtimestamp(now - now % 60, tz)
	for _ in range(8 * 1440):
		if t.minute in mi and t.hour in hr and t.month in mon:
			d, w = t.day in dom, t.isoweekday() % 7 in dow
			if (d or w) if (c[2] != "*" and c[4] != "*") else (d and w):
				return int(t.timestamp())
		t -= datetime.timedelta(minutes=1)
	return None


def slots(table: list[Station], now: int, tz: datetime.tzinfo) -> list[tuple[Station, int]]:
	"""Each station that has a slot in the last 8 days, in table order, with the epoch of its latest slot."""
	out = []
	for st in table:
		s = latest_slot(st.cron, now, tz)
		if s is not None:
			out.append((st, s))
	return out


def native_main(raw: str) -> str:
	"""FACTORY_MAIN_CHECKOUT as a native path with forward slashes, which every shell and Orca accept."""
	m = host.native_path(raw)
	return m.replace("\\", "/") if host.WINDOWS else m


def project_name(main: str) -> str:
	return main.rstrip("/").rsplit("/", 1)[-1]


def run_prompt(project: str, main: str, repo: str, section: str, task: str = "", lease: str = "") -> str:
	"""The prompt of one station run. `lease` ("<key>:<at>") is the run's own token: an old run's `factory lease done`
	never touches a new run's lease. The opening command is in the prompt, so the run spends no model call just to
	find RUN.md; it prints RUN.md and everything the station must read."""
	p = f"Project: {project} ({main}, GitHub {repo}). Station: {section}. Follow {main}/factory/RUN.md."
	if task:
		p += f" Task for this run: {task}."
	if lease:
		p += f" Lease: {lease}."
	start = f"{main}/factory/bin/{LAUNCHER} start {section}" + (f" {lease}" if lease else "")
	return (f"{p} Start with this one command; its first line WORKTREE=<path> is this run's worktree, "
		f"then it prints everything this station must read: {start}")


def run_name(station: str, now: datetime.datetime) -> str:
	"""The folder name of a run's workspace."""
	return f"bot-{station}-{now:%Y%m%dT%H%M%S}"


def station_of(name: str) -> str:
	"""The station whose run made the workspace folder `name` (the inverse of run_name), or "" for any other folder."""
	m = re.match(r"bot-(.+)-\d{8}T\d{6}$", name)
	return m[1] if m else ""
