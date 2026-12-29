"""where <item>: what happened to an item and its run, read from every place that knows, in one go (#76). A change's id is
followed to the item the change is for.

Each fact comes from its own source: the item and its labels from the tracker, the claim and the gate from the run log,
the workspace from git, the change from the forge, the chat from Orca. A fact that cannot be read prints as
"unknown (why)", never as a guess. Times print in this computer's time zone with the UTC time the run log uses beside
them. docs/agents/logs.md lists where each log lives and its clock.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone, tzinfo
from pathlib import Path

from factory import clock, host, runlog
from factory.context import Context
from factory.errors import Usage
from factory.orca import Orca
from factory.ports import Change, ChangeId, Forge, Item, Tracker, Unverified, branch_item

from . import lane as lanes

ITEM = re.compile(r"#?(\d+|[A-Z][A-Z0-9]*-\d+)")  # the ids ports.BRANCH_ITEM knows
HISTORY = 15  # run-log lines shown
CHATS = 5  # chats Orca is asked about
UNREAD = "the change could not be read"  # on the rows that need the item's PR; the `change` row says why


def unknown(why: str) -> str:
	return f"unknown ({why})"


def when(stamp: str, tz: tzinfo | None = None) -> str:
	"""A run-log time as local time with its offset, then the stamp as the run log has it. `tz` None: this computer's."""
	try:
		t = clock.parse(stamp)
	except ValueError:
		return stamp
	return f"{t.astimezone(tz):%Y-%m-%d %H:%M:%S %z} ({stamp})"


def worktrees(repo: Path) -> tuple[dict[str, Path], str]:
	"""Branch → path of every worktree of the repository with a branch checked out; ({}, why) when git cannot list them."""
	r = host.git(repo, "worktree", "list", "--porcelain")
	if r.returncode != 0:
		return {}, f"git worktree list: {git_reason(r.stderr) or f'exit code {r.returncode}'}"
	out, path = {}, None
	for line in r.stdout.splitlines():
		if line.startswith("worktree "):
			path = Path(line[len("worktree "):])
		elif line.startswith("branch refs/heads/") and path:
			out[line[len("branch refs/heads/"):]] = path
	return out, ""


def git_reason(stderr: str) -> str:
	"""Git's message up to its `fatal:` line; the general advice git prints after it says nothing about this failure."""
	said = []
	for line in filter(None, map(str.strip, stderr.splitlines())):
		said.append(line)
		if line.startswith("fatal:"):
			break
	return " ".join(said)


def remote_heads(repo: Path) -> tuple[dict[str, str] | None, str]:
	"""Branch → commit of origin's factory branches, read from origin itself (a fetched ref may be stale); None, why not."""
	r = host.git(repo, "ls-remote", "origin", "refs/heads/factory/*")
	if r.returncode != 0:
		return None, git_reason(r.stderr) or f"git ls-remote exit code {r.returncode}"
	heads = {}
	for line in r.stdout.splitlines():
		sha, _, ref = line.partition("\t")
		heads[ref.removeprefix("refs/heads/")] = sha
	return heads, ""


def local_state(path: Path) -> tuple[str, str]:
	"""(clean or the number of uncommitted changes, HEAD) of a worktree, or (unknown(why), "")."""
	status = host.git(path, "--no-optional-locks", "status", "--porcelain")  # without it, status rewrites the run's index
	head = host.git(path, "rev-parse", "HEAD")
	if status.returncode != 0 or head.returncode != 0:
		return unknown(f"git cannot read {path.as_posix()}"), ""
	dirty = len(status.stdout.splitlines())
	return f"{dirty} uncommitted change(s)" if dirty else "clean", head.stdout.strip()


def against_origin(path: Path, head: str, remote_sha: str | None, change: Change | None) -> str:
	"""HEAD against origin's head of the branch (`remote_sha`, None when origin has no such branch)."""
	if remote_sha is None:
		if change and change.state == "merged" and change.head_sha == head:
			return f"merged as #{change.id}; its branch is gone from origin"
		return "origin has no such branch"
	if remote_sha == head:
		return "pushed"
	counts = host.git(path, "rev-list", "--left-right", "--count", f"{remote_sha}...HEAD")
	if counts.returncode != 0:
		return f"origin is at {remote_sha[:12]}, which this clone has not fetched"
	behind, ahead = counts.stdout.split()
	return f"{ahead} ahead and {behind} behind origin"


def claim_line(lines: list[dict], refs: set[str]) -> dict | None:
	"""The latest claim of the item or its change in the run log."""
	claims = [x for x in lines if x.get("ref") in refs and x.get("outcome") == "claimed"]
	return claims[-1] if claims else None


@dataclass
class Where:
	"""What `where` found; each text is a fact or `unknown(why)`."""
	id: str
	item: Item | None = None
	branch: str = ""
	workspace: Path | None = None
	head: str = ""
	change: Change | None = None
	claim: dict | None = None
	facts: list[tuple[str, str]] = field(default_factory=list)


def _change(forge: Forge, id: str, since: str) -> tuple[Change | None, str]:
	"""The item's open change, else its latest one merged since `since`; (None, why) when the forge did not answer."""
	def mine(changes: list[Change]) -> list[Change]:
		return [c for c in changes if (branch_item(c.branch) or c.item) == id]
	try:
		found = mine(forge.query()) or mine(forge.merged_since(since))
	except Unverified as e:
		return None, str(e)
	return (found[-1] if found else None), ""


def _lane(ctx: Context, item: Item) -> str:
	"""The item's `builder:*` flags; for a ready item without one, the lane `claim` would work out (#139)."""
	named = ", ".join(sorted(f for f in item.flags if f.startswith("builder:")))
	if named or "ready" not in item.stages:
		return named or "none"
	try:
		return f"{lanes.lane_for(item.flags, lanes.staffed(ctx))} (worked out: no label sets it)"
	except (OSError, ValueError) as e:
		return unknown(f"the station table cannot be read: {e}")


def _item_of(forge: Forge, id: str) -> tuple[str, str]:
	"""(the item to look up, what to say first): `id` itself and "", or, when `id` is a change, the item the change is for."""
	try:
		change = forge.get(ChangeId(id))
	except Unverified:  # no change has that id, or the forge does not answer, which the facts then say
		return id, ""
	item = branch_item(change.branch) or change.item
	return (item, f"{id} is a pull request; its item is {item}") if item else (id, f"{id} is a pull request that names no item")


def gather(ctx: Context, tracker: Tracker, forge: Forge, id: str, orca: Orca, tz: tzinfo | None = None) -> Where:  # noqa: C901 older than the limit (#177)
	w = Where(id)
	repo = ctx.repo_root
	try:
		w.item = tracker.get(id)
	except Unverified as e:
		item_why = str(e)
	if w.item:
		stage = ", ".join(sorted(w.item.stages)) or "none"
		w.facts.append(("item", f"#{id} {w.item.title} · {'open' if w.item.open else 'closed'} · {w.item.url}"))
		w.facts.append(("stage", f"{stage} · lane {_lane(ctx, w.item)} · priority {w.item.priority.name.lower()}"))
	else:
		w.facts.append(("stage", unknown(f"the tracker did not answer: {item_why}")))

	since = w.item.created_at if w.item else clock.EPOCH
	w.change, change_why = _change(forge, id, since)
	trees, trees_why = worktrees(repo)
	local = {b: p for b, p in trees.items() if branch_item(b) == id}
	remote, remote_why = remote_heads(repo)
	pushed = {b: sha for b, sha in (remote or {}).items() if branch_item(b) == id}
	if w.change and w.change.state == "open":
		w.branch = w.change.branch
	else:
		w.branch = next(iter([*sorted(local), *sorted(pushed)]), w.change.branch if w.change else "")

	lines = list(runlog.read(ctx))
	refs = {f"issue#{id}"} | ({f"pr#{w.change.id}"} if w.change else set())
	w.claim = claim_line(lines, refs)

	if w.claim:
		c = w.claim
		ws = f" · in {c['ws']}" if c.get("ws") else " · workspace not logged"
		later = f" · a later claim on its PR is {unknown(UNREAD)}" if change_why else ""
		w.facts.append(("claimed", f"{c.get('station')} at {when(c.get('time', ''), tz)} ({c.get('result')}){ws}{later}"))
	else:
		on_pr = f"; a claim on its PR is unknown: {UNREAD}" if change_why else ""
		w.facts.append(("claimed", unknown(f"no claim of {' or '.join(sorted(refs))} in the run log{on_pr}")))

	w.workspace = local.get(w.branch)
	remote_sha = pushed.get(w.branch)
	no_origin = unknown(f"cannot reach origin: {remote_why}")
	if w.workspace:
		state, w.head = local_state(w.workspace)
		if w.head:
			compared = no_origin if remote is None else against_origin(w.workspace, w.head, remote_sha, w.change)
			state = f"{state}, {compared} · HEAD {w.head[:12]}"
		w.facts.append(("workspace", f"{w.workspace.as_posix()} on {w.branch}: {state}"))
	else:
		gone = f"no worktree has {w.branch} checked out" if w.branch else "no branch of this item found"
		w.facts.append(("workspace", unknown(trees_why) if trees_why else f"none ({gone})"))
		if remote is None:
			w.facts.append(("branch", no_origin))
		elif remote_sha:
			w.facts.append(("branch", f"{w.branch} on origin at {remote_sha[:12]}"))
	w.head = w.head or remote_sha or (w.change.head_sha if w.change else "")

	shas, earlier_unread = {w.head} if w.head else set(), False
	if w.head:
		branch_commits = host.git(repo, "rev-list", "--max-count=200", w.head, f"^origin/{ctx.cfg.get('FACTORY_BASE') or 'main'}")
		earlier_unread = branch_commits.returncode != 0
		shas |= set() if earlier_unread else set(branch_commits.stdout.split())
	gates = [x for x in lines if x.get("station") == "gate" and x.get("ref") == w.head]
	if not w.head:
		w.facts.append(("gate", unknown("no branch head to look up")))
	elif gates:
		g = gates[-1]
		w.facts.append(("gate", f"{g.get('result')} at {when(g.get('time', ''), tz)} on {w.head[:12]}"))
	else:
		w.facts.append(("gate", f"no gate run in the run log on {w.head[:12]}"))

	if w.change:
		c = w.change
		try:
			check = forge.check(c.head_sha).value
		except Unverified as e:
			check = unknown(str(e))
		stage = ", ".join(sorted(c.stages)) or "no stage"
		context = ctx.cfg.get("FACTORY_STATUS_CONTEXT") or "factory/checks"
		w.facts.append(("change", f"#{c.id} {c.state} · {stage} · {context} {check} on {c.head_sha[:12]} · {c.url}"))
	else:
		w.facts.append(("change", unknown(change_why) if change_why else "none open, none merged for this item"))

	mine = [x for x in lines if x.get("ref") in refs or x.get("ref") in shas]
	w.facts += _chats(mine, w.claim, bool(change_why), orca, tz)

	if change_why:
		w.facts.append(("log", unknown(f"lines logged on the item's PR: {change_why}")))
	if earlier_unread:
		w.facts.append(("log", unknown(f"gate runs on commits before {w.head[:12]}: git cannot list them in this clone")))
	if len(mine) > HISTORY:
		w.facts.append(("log", f"{len(mine) - HISTORY} earlier lines not shown"))
	for x in mine[-HISTORY:]:
		chat = f" · chat {x['session']}" if x.get("session") else ""
		note = f" · {x['note']}" if x.get("note") else ""
		w.facts.append(("log", f"{when(x.get('time', ''), tz)} {x.get('station')} {x.get('ref')} {x.get('result')}{chat}{note}"[:300]))
	return w


def _chats(mine: list[dict], claim: dict | None, change_unread: bool, orca: Orca, tz: tzinfo | None) -> list[tuple[str, str]]:
	"""Every chat that wrote one of the item's lines, newest first: the run that dropped the item may not be the latest one."""
	sessions = list(dict.fromkeys(x["session"] for x in reversed(mine) if x.get("session")))
	facts = [fact for s in sessions[:CHATS] for fact in _chat(s, orca, tz)]
	facts += [("chat", f"orca_session_id:{s} · not asked, older than the latest {CHATS}") for s in sessions[CHATS:]]
	if claim and not claim.get("session"):
		facts.append(("chat", unknown("the claim line names no chat (written before #76, or outside an Orca chat)")))
	elif not facts and not change_unread:
		facts.append(("chat", unknown("no claim in the run log")))
	if change_unread:
		facts.append(("chat", unknown(f"chats logged on the item's PR: {UNREAD}")))
	return facts


def _chat(session: str, orca: Orca, tz: tzinfo | None) -> list[tuple[str, str]]:
	chat, why = orca.chat(session)
	if chat is None:
		return [("chat", unknown(f"orca_session_id:{session}; {why}"))]
	updated = chat.get("updated")
	at = f" · updated {when(clock.stamp(datetime.fromtimestamp(updated / 1000, timezone.utc)), tz)}" if isinstance(updated, (int, float)) else ""
	title = f" · {chat['title']}" if chat.get("title") else ""
	said = " ".join(str(chat.get("said") or "").split())
	return [("chat", f"orca_session_id:{session} · {chat['state']}{title}{at}"),
		("last said", (said[:400] + ("…" if len(said) > 400 else "")) if said else "no reply in what Orca returned")]


def render(w: Where) -> str:
	return "\n".join(f"{label:<10} {text}" for label, text in w.facts)


def run(ctx: Context, tracker: Tracker, forge: Forge, args: list[str], orca: Orca | None = None,
		tz: tzinfo | None = None) -> int:
	asked = ITEM.fullmatch(args[0]) if len(args) == 1 else None
	if not asked:
		raise Usage("where <item>")
	id, said = _item_of(forge, asked[1])
	found = gather(ctx, tracker, forge, id, orca or Orca(), tz)
	if said:
		found.facts.insert(0, ("asked", said))
	print(render(found))
	return 0
