"""A claimed issue whose builder is gone: finish its run by opening the PR, or send the issue back to `ready` (#56).

`has-work` runs this only when its lane's WIP limit is full, so a healthy queue pays nothing for it. The tick skips a
station's precheck while its lease exists, so this runs once the lease is gone: released by `factory lease done`, by its TTL,
or by the tick once Orca no longer lists the run (`lease-ended`, tick.py).

The builder is gone when all of these hold; anything that cannot be read leaves the issue as it is:
- the factory claimed it: the run log has a `claimed` line for it from the lane's station (an issue moved to `building` by
  a person is never touched);
- no lease of the lane's stations exists (a station whose run is live holds one; without the Nhịp scheduler there is none);
- nothing moved for QUIET: not the claim, a run-log line of its workspace, the workspace's HEAD commit or a changed file.

Recovery, under the lane's claim lock: when the issue's branch is on origin, its HEAD passed the gate (run log) and
`open-pr`'s own checks pass, it opens the PR as the builder would have; otherwise the issue goes back to `ready` (its
`builder:` and `routed:` flags stay). Either way the issue gets a comment, the branch on origin is kept, and the dead
workspace goes through `factory cleanup`, which keeps one with uncommitted or unpushed work.
"""
from __future__ import annotations

import io
from datetime import datetime, timedelta, timezone
from pathlib import Path

from factory import cleanup, host, lease, runlog, stations
from factory.context import Context
from factory.errors import Die
from factory.orca import Orca
from factory.ports import Forge, Item, ItemId, Tracker

from . import open_pr

QUIET = timedelta(minutes=45)
_TIME = "%Y-%m-%dT%H:%M:%SZ"


def _when(text: str) -> datetime | None:
	try:
		return datetime.strptime(text, _TIME).replace(tzinfo=timezone.utc)
	except (TypeError, ValueError):
		return None


def _claim(ctx: Context, lane: str, id: str) -> dict | None:
	"""The run log's newest `claimed` line for the issue from the lane's station, or None."""
	found = None
	for r in runlog.read(ctx):
		if r.get("station") == f"builder-{lane}" and r.get("ref") == f"issue#{id}" and r.get("result") == "claimed":
			found = r
	return found


def _lease_held(ctx: Context, lane: str) -> bool:
	"""True when a station of the lane holds a lease, or the station table cannot be read."""
	try:
		keys = [st.key for st in stations.load(ctx.factory_dir / "stations.tsv") if st.section == f"builder-{lane}"]
	except (OSError, ValueError):
		return True
	return any(lease.read(ctx.state_dir, k) is not None for k in keys)


def _workspace(ctx: Context, lane: str, id: str, claim: dict) -> Path | None:
	"""The dead run's worktree: the one the claim line names, else a bot-builder-<lane>-* on the issue's branch."""
	for d in cleanup.bot_worktrees(ctx.repo_root):  # git lists every worktree of the repo from any one of them
		if d.name == claim.get("ws"):
			return d
		if d.name.startswith(f"bot-builder-{lane}-"):
			if host.git(d, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip().startswith(f"factory/{id}-"):
				return d
	return None


def _last_move(ctx: Context, claim: dict, ws: Path | None) -> datetime | None:
	"""The newest sign of life: the claim, a run-log line of the workspace, its HEAD commit, a changed file in it. None
	when the claim's time cannot be read."""
	last = _when(claim.get("time"))
	if last is None or ws is None:
		return last
	times = [last]
	times += [t for r in runlog.read(ctx) if r.get("ws") == ws.name and (t := _when(r.get("time")))]
	commit = host.git(ws, "log", "-1", "--format=%ct").stdout.strip()
	if commit.isdigit():
		times.append(datetime.fromtimestamp(int(commit), timezone.utc))
	for line in host.git(ws, "status", "--porcelain", "--untracked-files=all").stdout.splitlines():
		try:
			times.append(datetime.fromtimestamp((ws / line[3:].split(" -> ")[-1].strip('"')).stat().st_mtime, timezone.utc))
		except OSError:  # deleted files leave no time
			pass
	return max(times)


def gone(ctx: Context, lane: str, id: str, now: datetime) -> str:
	"""Why the builder of claimed issue `id` is gone, or "" when it may be alive or the factory did not claim the issue."""
	claim = _claim(ctx, lane, id)
	if claim is None or _lease_held(ctx, lane):
		return ""
	ws = _workspace(ctx, lane, id, claim)
	last = _last_move(ctx, claim, ws)
	if last is None or now - last < QUIET:
		return ""
	where = f"its workspace {ws.name}" if ws else "no workspace on its branch"
	return (f"no run of builder-{lane} holds a lease, and nothing moved since {last:{_TIME}} "
		f"({int((now - last).total_seconds() // 60)} minutes: claim, run log, {where})")


def _pushed(ctx: Context, id: str) -> tuple[str, str]:
	"""(branch, sha) of the issue's only `factory/<id>-*` branch on origin; ("", "") for none or several."""
	host.git(ctx.repo_root, "fetch", "-q", "origin")
	r = host.git(ctx.repo_root, "for-each-ref", "--format=%(refname:strip=3) %(objectname)", f"refs/remotes/origin/factory/{id}-*")
	refs = [line.split() for line in r.stdout.splitlines() if line.strip()]
	return (refs[0][0], refs[0][1]) if r.returncode == 0 and len(refs) == 1 else ("", "")


def _gate_passed(ctx: Context, sha: str) -> bool:
	return any(r.get("station") == "gate" and r.get("ref") == sha and r.get("result") == "pass" for r in runlog.read(ctx))


def _drop_workspace(ctx: Context, orca: Orca, ws: Path, branch: str) -> str:
	"""Remove the dead workspace through `factory cleanup`; returns what happened to it. One kept for its unsaved work lets
	go of the branch (detached HEAD, the files stay), so the next claim can check the branch out."""
	out = io.StringIO()
	cleanup.run(ctx, [ws.as_posix()], main=ctx.repo_root, out=out, err=out, orca=orca)
	if not ws.exists():
		return f"removed {ws.name}"
	if branch and host.git(ws, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip() == branch:
		host.git(ws, "switch", "-q", "--detach")
	return " ".join(out.getvalue().split()) or f"kept {ws.as_posix()} (uncommitted or unpushed work)"


def _recover(ctx: Context, tracker: Tracker, forge: Forge, orca: Orca, lane: str, item: Item, why: str) -> None:
	"""Open the issue's PR, or send it back to ready."""
	claim = _claim(ctx, lane, item.id) or {}
	ws = _workspace(ctx, lane, item.id, claim)
	branch, sha = _pushed(ctx, item.id)
	pr, not_pr = "", ""
	if not sha:
		not_pr = "no single branch of it on origin"
	elif not _gate_passed(ctx, sha):
		not_pr = f"the gate never passed on {branch}'s HEAD {sha[:12]}"
	else:
		try:
			pr = open_pr.open_pr(ctx, tracker, forge, item.id, branch, sha)
		except Die as e:
			not_pr = str(e)
	if not pr:
		tracker.set_stage(item.id, "ready")
	place = _drop_workspace(ctx, orca, ws, branch) if ws else "none found"
	head = f"🩺 Builder·{lane} claimed this at {claim.get('time', '?')} and is gone: {why}."
	if pr:
		did = f"Its branch `{branch}` passed the gate on {sha[:12]}, so the factory finished the run and opened PR #{pr}."
	else:
		kept = f" The branch `{branch}` is kept on origin; the next build continues from it." if branch else ""
		did = f"Back to **ready** (could not open the PR: {not_pr}).{kept}"
	tracker.comment(item.id, f"{head}\n\n{did} Workspace: {place}.")
	if not pr:
		runlog.append(ctx, f"builder-{lane}", f"issue#{item.id}", "recovered", "0", why)


def recover(ctx: Context, tracker: Tracker, forge: Forge, lane: str, building: list[Item], *,
		now: datetime | None = None, orca: Orca | None = None) -> int:
	"""Recover each of the lane's `building` issues whose builder is gone; returns how many left `building`."""
	now = now or datetime.now(timezone.utc)
	dead = [(i, why) for i in building if (why := gone(ctx, lane, i.id, now))]
	if not dead:
		return 0
	done = 0
	with host.lock(ctx.state_dir / f"claim-{lane}.lock", 30) as held:
		if not held:
			return 0
		orca = orca or Orca()
		for item, _ in dead:
			fresh = tracker.get(ItemId(item.id))  # a claim may have moved it while we waited for the lock
			why = gone(ctx, lane, fresh.id, now) if "building" in fresh.stages else ""
			if why:
				_recover(ctx, tracker, forge, orca, lane, fresh, why)
				done += 1
	return done
