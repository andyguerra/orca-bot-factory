"""The bots' instructions name only `factory` commands and repo files that exist (#282). Run by test.sh on its fresh install:
python -I check_instructions.py <repo with a fresh install>

It reads the code spans and code blocks of INSTRUCTIONS. A path counts as this repo's only when its first folder, or a bare
file name, is or once was in the repo (git history), so an old name fails after a rename and a name the check does not
know (a state file, a branch, another project's folder) passes."""
from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Callable, Iterable, Iterator

ROOT = Path(__file__).resolve().parents[2]
INSTRUCTIONS = ("lines/dev/PLAYBOOK.md", "lines/dev/RUN-line.md", "lines/dev/roles/*.md", "engine/RUN.md", "bots/*/SOUL.md", "AGENTS.md",
	"skill/*.md", ".claude/skills/*.md", "docs/agents/*.md")  # git pathspecs: * also crosses folders
# Where a relative path may start, besides the root and the text's own folder: the installed factory/ and its two sources.
BASES = ("", "factory/", "engine/", "lines/dev/")
# A path that is right although it is not here -> why. One that ends in / covers what is under it.
EXCEPTIONS = {
	"docs/product/": "in the project the factory works on: its goals",
	".factory/": "in the project the factory works on: its settings and role notes, not all of which this repo has; a revert of #271 keeps this line",
	"docs/brand/": "in the project the factory works on: its final brand material",
	"docs/architecture/": "in the project the factory works on: its architecture notes",
	"docs/handoffs/README.md": "in the project the factory works on, and only read when it has one (PLAYBOOK, Builder step 3)",
	"docs/reviews/": "must not exist: the PLAYBOOK forbids committing review evidence there",
	"docs/site/content/docs/": "in Orca's repo, stablyai/orca",
	"factory/checks": "the name of a commit status, not a file (FACTORY_STATUS_CONTEXT)",
	"project.env": "in an install with a board: setup-github.sh writes it",
}


def code(text: str) -> Iterator[tuple[int, str]]:
	"""Each line of each code block, and each code span (which may wrap), after its line number."""
	fenced, prose = False, []
	for n, line in enumerate(text.splitlines(), 1):
		fence = line.lstrip().startswith("```")
		if fenced and not fence:
			yield n, line
		fenced ^= fence
		prose.append("" if fenced or fence else line)
	for span in re.finditer(r"(?<!`)(`+)(?!`)((?:(?!\n[ \t]*\n).)+?)(?<!`)\1(?!`)", "\n".join(prose), re.S):
		first = span.string.count("\n", 0, span.start()) + 1
		for i, line in enumerate(span[2].split("\n")):
			yield first + i, line


COMMAND = re.compile(r"(?:(?:^|[;&|(]|\b(?:do|then|if|!))\s*(?:\w+=\S*\s+)*|/bin/)factory(?:\.cmd)?\s+([a-z][\w-]*)")


def commands(line: str) -> list[str]:
	"""The <command> of each `factory <command>` that the shell would run; "factory" inside a sentence is not one."""
	return COMMAND.findall(line)


def paths(line: str) -> list[str]:
	"""The words that may be a path of the repo, each <placeholder> and $variable in them as a *."""
	line = re.sub(r"(?:<repo>|~/orca-bot-factory)/", "", line)
	line = re.sub(r"<[^<>]*>|\{[^{}]*\}|(?<=[\w/.-])\$\w+|…", "*", line)
	words = (w.rstrip(".,:").removeprefix("./") for w in re.split(r"[\s\"'`;|&()=,\[\]]+", re.sub(r":\d+\b", "", line)))
	return [w for w in words if re.match(r"[\w.]", w) and "://" not in w and not re.match(r"[A-Za-z]:|\.\./|\.git/", w) and ("/" in w or "." in w)]


def with_folders(files: Iterable[str]) -> set[str]:
	"""The files and every folder above them, a folder with a / at its end."""
	return {f[:i + 1] for f in files for i, c in enumerate(f) if c == "/"} | set(files)


def fits(name: str, there: set[str]) -> bool:
	if "*" not in name:
		return name in there or name + "/" in there
	pattern = re.compile("[^/]*".join(map(re.escape, name.split("*"))) + "/?")
	return any(map(pattern.fullmatch, there))


def problems(texts: dict[str, str], known: Callable[[str], bool], files: set[str], once: set[str], exceptions: dict[str, str]) -> list[str]:
	"""One line per name that does not exist and per exception nothing needs. `files`: what the repo and a fresh install hold;
	`once`: every path the repo ever had."""
	there, ever = with_folders(files), with_folders(files | once)
	basenames, ever_basenames = ({p.rsplit("/", 1)[-1] for p in s} for s in (files, files | once))
	out, used = [], set()
	for text, content in texts.items():
		bases = (*BASES, text.rsplit("/", 1)[0] + "/" if "/" in text else "")
		for n, line in code(content):
			out += [f"{text}:{n}: no command `factory {c}`" for c in commands(line) if not known(c)]
			for p in paths(line):
				if "/" not in p:
					missing = p in ever_basenames and p not in basenames
				else:
					ours = any(b + p.split("/", 1)[0] + "/" in ever for b in bases)
					missing = ours and not any(fits(b + p, there) for b in bases)
				if not missing:
					continue
				excused = [e for e in exceptions if p == e or e.endswith("/") and p.startswith(e)]
				used.update(excused)
				if not excused:
					out.append(f"{text}:{n}: no file `{p}`")
	return out + [f"exception `{e}`: no text needs it any more, remove it from EXCEPTIONS" for e in exceptions if e not in used]


def git(*args: str) -> set[str]:
	r = subprocess.run(["git", "-C", str(ROOT), "-c", "core.quotePath=false", *args], capture_output=True, check=True)
	return set(filter(None, r.stdout.decode("utf-8").splitlines()))


def main(install: Path) -> int:
	sys.stdout.reconfigure(encoding="utf-8")
	sys.dont_write_bytecode = True
	sys.path.insert(0, str(install / "factory/py"))
	from factory import cli
	# The tracked factory/ is an older install: the fresh one stands for it.
	files = {f for f in git("ls-files") if not f.startswith("factory/")}
	files |= {Path(d, f).relative_to(install).as_posix() for d, _, names in os.walk(install / "factory") for f in names}
	texts = {f: (ROOT / f).read_text(encoding="utf-8") for f in sorted(git("ls-files", "--", *INSTRUCTIONS))}
	found = problems(texts, lambda c: cli._find(c) is not None, files, git("log", "--format=", "--name-only", "--no-renames"), EXCEPTIONS)
	print("\n".join(found) or f"{len(texts)} files")
	return 1 if found else 0


if __name__ == "__main__":
	sys.exit(main(Path(sys.argv[1]).resolve()))
