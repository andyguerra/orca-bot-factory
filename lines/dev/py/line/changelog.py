"""The changelog file a factory change must add (#59): a branch of the factory's own repo that changes `engine/` or
`lines/` (outside `tests/` and `changelog/`) adds a new file under lines/dev/changelog/, so the Improver can measure the
change, unless it says `Changelog: none (<reason>)`. `open-pr` reads that line in the PR summary; tools/dev/verify.sh runs
this file, which reads it in the branch's last commit message, since CI never sees the summary.

Standard library only, so verify.sh can run it by path from the source tree: python -I changelog.py <base>
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

FOLDER = "lines/dev/changelog"
WATCHED = ("engine", "lines")
EXEMPT = re.compile(r"^Changelog: none \(\S.*\)", re.M)


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess:
	return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, encoding="utf-8", errors="replace")


def _names(repo: Path, *args: str) -> list[str]:
	r = _git(repo, "diff", "--name-only", "--no-renames", "-z", *args)
	return [p for p in r.stdout.split("\0") if p]


def missing(repo: Path, base: str, head: str, exempt: str, item: str, where: str) -> str:
	"""Why `head` needs a changelog file it lacks, compared with its merge base with `base`; "" when it needs none or has
	one. `exempt` is the text that may carry the `Changelog: none (...)` line, `where` names that text in the message."""
	mb = _git(repo, "merge-base", base, head)
	if mb.returncode != 0:
		return f"cannot check the changelog file: no merge base of {base} and {head} ({(mb.stderr or mb.stdout).strip()})"
	mb_sha = mb.stdout.strip()
	if _git(repo, "cat-file", "-e", f"{mb_sha}:{FOLDER}").returncode != 0:
		return ""  # not the factory's own repo: a project's own engine/ folder is not factory code
	changed = [p for p in _names(repo, mb_sha, head)
		if p.split("/")[0] in WATCHED and not {"tests", "changelog"} & set(p.split("/")[:-1])]
	if not changed or _names(repo, "--diff-filter=A", mb_sha, head, "--", f"{FOLDER}/") or EXEMPT.search(exempt):
		return ""
	return (f"the branch changes {changed[0]}" + (f" and {len(changed) - 1} more factory file(s)" if len(changed) > 1 else "")
		+ f" but adds no file under {FOLDER}/: add {FOLDER}/<YYYY-MM-DD>-{item}.md with the one line PLAYBOOK §Builder step 7"
		f" gives, or, for a pure test or doc fix, a line `Changelog: none (<reason>)` in {where}")


def on_branch(repo: Path, base: str) -> str:
	"""verify.sh's check of HEAD. The exception line is read from the last commit that is not a merge: in CI, HEAD is
	GitHub's merge of the PR into the base, whose message never has it."""
	last = _git(repo, "log", "--no-merges", "-1", "--format=%B", f"{base}..HEAD").stdout
	return missing(repo, base, "HEAD", last, "<issue>", "the branch's last commit message")


def main(argv: list[str]) -> int:
	if len(argv) != 1:
		print("usage: changelog.py <base ref>", file=sys.stderr)
		return 2
	top = _git(Path.cwd(), "rev-parse", "--show-toplevel")
	if top.returncode != 0:
		print("changelog.py: run it inside the checkout to check", file=sys.stderr)
		return 2
	why = on_branch(Path(top.stdout.strip()), argv[0])
	if why:
		sys.stdout.reconfigure(encoding="utf-8")  # Windows defaults to cp1252, which cannot print "§"
		print(why)
		return 1
	return 0


if __name__ == "__main__":
	sys.exit(main(sys.argv[1:]))
