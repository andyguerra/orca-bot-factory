"""Protected paths (FACTORY_PROTECTED_PATHS, #160): files that decide whether a PR is good enough. A PR that changes one, or whose
list of files cannot be read, is merged only after the owner approved the commit that passed.

`verdict` and `ship` both ask here. The setting reaches them from the base branch as just fetched, so a PR that edits the list is
judged by the old one. The bots use the owner's GitHub account, so no label, comment or `factory stage` move there tells the two
apart. The owner approves in Orca instead, with a button on the PR's Needs you item, and Orca records who pressed it
(`Orca.owner_answers`). The question names the PR and the commit, so an approval never covers another one."""
from __future__ import annotations

import time

from factory import notify
from factory.context import Context
from factory.orca import APPROVE
from factory.ports import Change, Forge, Unverified

from .combination import MAX_NAMES

PAUSES = (1, 3)  # seconds before each new try to read a list of files: one failed request is no reason to ask the owner


def _covers(path: str, file: str) -> bool:
	"""Letter case does not count: on Windows `Test.sh` is the file `test.sh`."""
	path, file = path.rstrip("/").casefold(), file.casefold()
	return file == path or file.startswith(f"{path}/")


def _files(forge: Forge, change: Change) -> list[str]:
	for pause in PAUSES:
		try:
			return forge.files(change.id, change.head_sha)
		except Unverified:
			time.sleep(pause)
	return forge.files(change.id, change.head_sha)


def why_held(ctx: Context, forge: Forge, change: Change) -> str:
	"""Why the change needs the owner's approval; "" when it does not."""
	paths = ctx.cfg.get("FACTORY_PROTECTED_PATHS").split()
	if not paths:
		return ""
	try:
		files = _files(forge, change)
	except Unverified as e:
		return f"the list of files it changes could not be read ({e})"
	hit = sorted({f for f in files if any(_covers(p, f) for p in paths)})
	if not hit:
		return ""
	shown = ", ".join(f"`{f.replace('`', '')}`" for f in hit[:MAX_NAMES])
	return f"it changes protected files: {shown}" + (f" and {len(hit) - MAX_NAMES} more" if len(hit) > MAX_NAMES else "")


def _question(change: Change, sha: str) -> str:
	return f"May PR #{change.id} be merged as it was checked at {sha[:12]}?"


def owner_approved(change: Change, sha: str) -> bool:
	"""Whether the owner's last answer about this commit is yes. Raises Unverified when Orca does not tell."""
	return notify.owner_answers(notify.own_work(change)[0], _question(change, sha))[-1:] == [APPROVE]


def ask_owner(ctx: Context, forge: Forge, change: Change, sha: str, why: str) -> None:
	"""Ask the owner about the PR, which the caller has moved to `needs-human`, and say on it why it waits."""
	link, title = notify.own_work(change)
	notify.needs_human(ctx, f"pr#{change.id}", change.item or change.id, f"PR #{change.id} passed its checks, but {why}. Only you can "
		"approve it, with a button on this item. The bot then follows factory/PLAYBOOK.md, \"Protected files\".",
		link=link, title=title, ask=_question(change, sha))
	forge.comment(change.id, f"→ **needs-human**: {sha[:12]} passed, but {why}. Only the owner can approve that "
		f"(`FACTORY_PROTECTED_PATHS`), with the **{APPROVE}** button on the item \"{title}\" in Orca. A label or a comment here "
		f"does not count. After that, `factory stage pr {change.id} approved` lets the Shipper merge it.")
