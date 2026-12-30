"""The brief: exactly what a station run needs to read, instead of the whole PLAYBOOK.md (the model re-reads everything
already printed on every call): RUN.md (+ the line's RUN-line.md), the combined settings, the station's role notes of every
layer, and its PLAYBOOK sections. Which sections, and whether AGENTS.md is printed, comes from the line's factory/brief.tsv:
    <station glob><TAB><regex of "## " headings><TAB><1 = print AGENTS.md, 0 = not>   (first matching row wins)
"""
from __future__ import annotations

import fnmatch
import re
from pathlib import Path

from .config import RoleNote
from .errors import Die

DEFAULT_HEADINGS = "^## Stages"
WHOSE = {"program": "the program's notes", "project": "the project's notes, from the main branch", "pc": "the owner's notes on this PC"}


def _read(p: Path) -> str:
	try:
		return p.read_text(encoding="utf-8")
	except FileNotFoundError:
		raise Die(f"{p} not found: is factory/ committed to the base branch?") from None


def _optional(p: Path) -> str | None:
	return p.read_text(encoding="utf-8") if p.is_file() else None


def sections(playbook: str, headings: str) -> str:
	"""Every "## ..." section of the PLAYBOOK whose heading line matches the regex, heading included."""
	pattern, keep, out = re.compile(headings), False, []
	lines = playbook.split("\n")
	if lines and lines[-1] == "":
		lines.pop()
	for line in lines:
		if line.startswith("## "):
			keep = bool(pattern.search(line))
		if keep:
			out.append(line + "\n")
	return "".join(out)


def row_for(brief_tsv: str, station: str) -> tuple[str, bool]:
	"""(heading regex, print AGENTS.md) from the first brief.tsv row whose glob matches the station."""
	for line in brief_tsv.splitlines():
		glob, _, rest = line.partition("\t")
		if not glob or glob.startswith("#"):
			continue
		if fnmatch.fnmatchcase(station, glob):
			cols = rest.split("\t")
			return cols[0], (cols[1] if len(cols) > 1 and cols[1] else "1") == "1"
	return DEFAULT_HEADINGS, True


def build(factory_dir: Path, station: str, settings: str, notes: list[RoleNote]) -> str:
	"""The text `factory start` prints after the WORKTREE line, read from the run's own worktree (factory_dir is its factory/),
	but for `settings` (NAME=value lines) and `notes` (every station's, lowest layer first), which have layers."""
	root = factory_dir.parent
	tsv = _optional(factory_dir / "brief.tsv")
	headings, agents = row_for(tsv, station) if tsv is not None else (DEFAULT_HEADINGS, True)
	out = "===== factory/RUN.md\n" + _read(factory_dir / "RUN.md")
	if (run_line := _optional(factory_dir / "RUN-line.md")) is not None:
		out += "\n===== factory/RUN-line.md\n" + run_line
	out += "\n===== The settings, all layers combined (factory/defaults/config.sh says what each one does)\n" + settings
	for note in notes:
		if note.station == station:
			out += f"\n===== {note.file.as_posix()} ({WHOSE[note.source]})\n" + note.text
	out += f"\n===== factory/PLAYBOOK.md (only the sections of station {station})\n" + sections(_read(factory_dir / "PLAYBOOK.md"), headings)
	agents_md = _optional(root / "AGENTS.md")
	if agents and agents_md is not None:
		out += "\n===== AGENTS.md\n" + agents_md
	elif agents:
		out += "\n(No AGENTS.md at the repo root.)\n"
	else:
		out += f"\n(This station does not change code, so AGENTS.md is not printed; read {root.as_posix()}/AGENTS.md if needed.)\n"
	return out + "\n(Team rules and the other sections: factory/PLAYBOOK.md. Read more only when a section above points there.)\n"
