"""where <item>: what happened to an item and its run, read from every place that knows, in one go (#76).

Each fact comes from its own source: the item and its labels from the tracker, the claim and the gate from the run log,
the workspace from git, the change from the forge, the chat from Orca. A fact that cannot be read prints as
"unknown (why)", never as a guess. Times print in this computer's time zone with the UTC time the run log uses beside
them. docs/agents/logs.md lists where each log lives and its clock.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone, tzinfo
from pathlib import Path

from factory import clock, host, runlog
from factory.context import Context
from factory.errors import Usage
from factory.orca import Orca
from factory.ports import Change, Forge, Item, Tracker, Unverified

HISTORY = 15  # run-log lines shown


def unknown(why: str) -> str:
	return f"unknown ({why})"


def when(stamp: str, tz: tzinfo | None = None) -> str:
	"""A run-log time as local time with its offset, then the UTC time as the run log has it. `tz` None: this computer's."""
	try:
		t = clock.parse(stamp)
	except ValueError:
		return stamp
	return f"{t.astimezone(tz):%Y-%m-%d %H:%M:%S %z} ({t:%H:%M:%SZ})"


def worktrees(repo: Path) -> dict[str, Path]:
	"""Branch → path of every worktree of the repository with a branch checked out (`git worktree list --porcelain`)."""
	out, path = {}, None
	for line in host.git(repo, "worktree", "list", "--porcelain").stdout.splitlines():
		if line.startswith("worktree "):
			path = Path(line[len("worktree "):])
		elif line.startswith("branch refs/heads/") and path:
			out[line[len("branch refs/heads/"):]] = path
	return out


def remote_heads(repo: Path, pattern: str) -> tuple[dict[str, str] | None, str]:
	"""Branch → commit of origin's branches matching the glob, read from origin itself (a fetched ref may be stale)."""
	r = host.git(repo, "ls-remote", "origin", f"refs/heads/{pattern}")
	if r.returncode != 0:
		return None, (r.stderr.strip().splitlines() or [f"git ls-remote exit code {r.returncode}"])[-1]
	heads = {}
	for line in r.stdout.splitlines():
		sha, _, ref = line.partition("\t")
		heads[ref.removeprefix("refs/heads/")] = sha
	return heads, ""


def git_state(path: Path, remote_sha: str | None) -> str:
	"""Clean or not, and HEAD against origin's head of the branch (`remote_sha`, None when origin has no such branch)."""
	status = host.git(path, "status", "--porcelain")
	head = host.git(path, "rev-parse", "HEAD")
	if status.returncode != 0 or head.returncode != 0:
		return unknown(f"git cannot read {path.as_posix()}")
	dirty = len(status.stdout.splitlines())
	parts = [f"{dirty} uncommitted change(s)" if dirty else "clean"]
	head_sha = head.stdout.strip()
	if remote_sha is None:
		parts.append("not pushed (origin has no such branch)")
	elif remote_sha == head_sha:
		parts.append("pushed")
	else:
		counts = host.git(path, "rev-list", "--left-right", "--count", f"{remote_sha}...HEAD")
		if counts.returncode == 0:
			behind, ahead = counts.stdout.split()
			parts.append(f"{ahead} ahead and {behind} behind origin")
		else:
			parts.append(f"origin is at {remote_sha[:12]}, which this clone has not fetched")
	return f"{', '.join(parts)} · HEAD {head_sha[:12]}"


def claim_line(lines: list[dict], refs: set[str]) -> dict | None:
	"""The latest claim of the item or its change in the run log."""
	claims = [x for x in lines if x.get("ref") in refs and x.get("outcome") == "claimed"]
	return claims[-1] if claims else None


@dataclass
class Where:
	"""What `where` found; each text is a fact or `unknown(why)`. #56 reads the same facts to tell a builder is gone."""
	id: str
	item: Item | None = None
	branch: str = ""
	workspace: Path | None = None
	head: str = ""
	change: Change | None = None
	claim: dict | None = None
	facts: list[tuple[str, str]] = field(default_factory=list)


def _change(forge: Forge, id: str, branch: str, since: str) -> tuple[Change | None, str]:
	"""The open change on the branch, else the latest one merged since `since` that names the item."""
	try:
		if branch:
			found = forge.find_open(branch)
			if found:
				return found, ""
		merged = [c for c in forge.merged_since(since) if c.item == id]
		return (merged[-1] if merged else None), ""
	except Unverified as e:
		return None, str(e)


def gather(ctx: Context, tracker: Tracker, forge: Forge, id: str, orca: Orca, tz: tzinfo | None = None) -> Where:
	w = Where(id)
	repo = ctx.repo_root
	try:
		w.item = tracker.get(id)
	except Unverified as e:
		item_why = str(e)
	if w.item:
		lane = ", ".join(sorted(f for f in w.item.flags if f.startswith("builder:"))) or "none"
		stage = ", ".join(sorted(w.item.stages)) or "none"
		w.facts.append(("item", f"#{id} {w.item.title} · {'open' if w.item.open else 'closed'} · {w.item.url}"))
		w.facts.append(("stage", f"{stage} · lane {lane} · priority {w.item.priority.name.lower()}"))
	else:
		w.facts.append(("stage", unknown(f"the tracker did not answer: {item_why}")))

	prefix = f"factory/{id}-"
	local = {b: p for b, p in worktrees(repo).items() if b.startswith(prefix)}
	remote, remote_why = remote_heads(repo, f"{prefix}*")
	w.branch = sorted(local)[0] if local else sorted(remote or {})[0] if remote else ""

	lines = list(runlog.read(ctx))
	since = w.item.created_at if w.item else clock.EPOCH
	w.change, change_why = _change(forge, id, w.branch, since)
	if w.change and not w.branch:
		w.branch = w.change.branch
	refs = {f"issue#{id}"} | ({f"pr#{w.change.id}"} if w.change else set())
	w.claim = claim_line(lines, refs)

	if w.claim:
		c = w.claim
		ws = f" · in {c['ws']}" if c.get("ws") else " · workspace not logged"
		w.facts.append(("claimed", f"{c.get('station')} at {when(c.get('time', ''), tz)} ({c.get('result')}){ws}"))
	else:
		w.facts.append(("claimed", unknown(f"no claim of {' or '.join(sorted(refs))} in the run log")))

	w.workspace = local.get(w.branch)
	remote_sha = (remote or {}).get(w.branch)
	if w.workspace:
		state = git_state(w.workspace, remote_sha) if remote is not None else unknown(f"cannot reach origin: {remote_why}")
		w.facts.append(("workspace", f"{w.workspace.as_posix()} on {w.branch}: {state}"))
		w.head = host.git(w.workspace, "rev-parse", "HEAD").stdout.strip()
	else:
		gone = f"no worktree has {w.branch} checked out" if w.branch else f"no branch {prefix}* in a worktree, on origin or in a change"
		w.facts.append(("workspace", f"none ({gone})"))
		if remote is None:
			w.facts.append(("branch", unknown(f"cannot reach origin: {remote_why}")))
		elif remote_sha:
			w.facts.append(("branch", f"{w.branch} on origin at {remote_sha[:12]}"))
		w.head = remote_sha or (w.change.head_sha if w.change else "")

	shas = {w.head} if w.head else set()
	if w.head:
		branch_commits = host.git(repo, "rev-list", "--max-count=200", w.head, f"^origin/{ctx.cfg.get('FACTORY_BASE') or 'main'}")
		shas |= set(branch_commits.stdout.split()) if branch_commits.returncode == 0 else set()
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

	w.facts += _chat(w.claim, orca, tz)

	mine = [x for x in lines if x.get("ref") in refs or x.get("ref") in shas]
	for x in mine[-HISTORY:]:
		note = f" · {x['note']}" if x.get("note") else ""
		w.facts.append(("log", f"{when(x.get('time', ''), tz)} {x.get('station')} {x.get('ref')} {x.get('result')}{note}"[:300]))
	return w


def _chat(claim: dict | None, orca: Orca, tz: tzinfo | None) -> list[tuple[str, str]]:
	session = (claim or {}).get("session")
	if not session:
		why = "no claim in the run log" if not claim else "the claim line names no chat; lines before #76 never do"
		return [("chat", unknown(why))]
	chat, why = orca.chat(session)
	if chat is None:
		return [("chat", unknown(f"orca_session_id:{session}; {why}"))]
	updated = chat.get("updated")
	at = f" · updated {when(clock.stamp(datetime.fromtimestamp(updated / 1000, timezone.utc)), tz)}" if isinstance(updated, (int, float)) else ""
	title = f" · {chat['title']}" if chat.get("title") else ""
	said = " ".join(str(chat.get("said") or "").split())
	return [("chat", f"orca_session_id:{session} · {chat['state']}{title}{at}"),
		("last said", (said[:400] + ("…" if len(said) > 400 else "")) if said else "nothing")]


def render(w: Where) -> str:
	return "\n".join(f"{label:<10} {text}" for label, text in w.facts)


def run(ctx: Context, tracker: Tracker, forge: Forge, args: list[str], orca: Orca | None = None,
		tz: tzinfo | None = None) -> int:
	if len(args) != 1 or not args[0].lstrip("#"):
		raise Usage("where <item>")
	print(render(gather(ctx, tracker, forge, args[0].lstrip("#"), orca or Orca(), tz)))
	return 0
