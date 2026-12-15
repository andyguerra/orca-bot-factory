"""The `Needs:` line that a builder's PR summary and a reviewer's or QA's verdict report must carry (#26): what each need
the role file's steps name was done with. A list the run only reads gets skipped, so `open-pr`, `verdict` and `post`
refuse text without the line."""
from __future__ import annotations

import re

from factory.errors import Die

FORMAT = 'Needs: <need> → <skill or "by hand">'
LINE = re.compile(r"^Needs: \S.* → \S", re.M)


def require(text: str, what: str) -> None:
	if not LINE.search(text):
		raise Die(f"{what} has no `{FORMAT}` line: add one, with one entry per need your role file's steps name. Nothing written.")
