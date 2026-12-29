"""The `Needs:` line that a builder's PR summary and a reviewer's or QA's verdict report must carry (#26): what each need
the role file's steps name was done with. A list the run only reads gets skipped, so `open-pr`, `verdict`, `post`
and `propose` refuse text without the line."""
from __future__ import annotations

import re
from pathlib import Path

from factory.errors import Die

FORMAT = 'Needs: <need> → <skill or "by hand">'
# The placeholder itself is no answer, nor as QA's report template has it, with ` · …` after it (#278).
LINE = re.compile(rf"^(?!{re.escape(FORMAT)}(?: · …)?\s*$)Needs: \S.* → \S", re.M)


def require(text: str, what: str) -> None:
	if not LINE.search(text):
		raise Die(f"{what} has no `{FORMAT}` line: add one, with one entry per need your role file's steps name. Nothing written.")


def read(path: str) -> str:
	"""The text of a file that must carry the line."""
	try:
		text = Path(path).read_text(encoding="utf-8", errors="replace").rstrip("\n")
	except OSError as e:
		raise Die(f"cannot read {path}: {e.strerror}") from e
	require(text, path)
	return text
