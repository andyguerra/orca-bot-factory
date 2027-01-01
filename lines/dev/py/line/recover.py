"""A claimed issue whose builder is gone: finish its run by opening the PR, or send the issue back to `ready` (#56).
A sent-back PR whose builder is gone goes back to `rework` (#239, `recover_rework`).

`has-work` recovers issues only when its lane's WIP limit is full, so a healthy queue pays nothing for it, and looks for
sent-back PRs each time. The tick skips a station's precheck while its lease exists, so this runs once the lease is gone:
released by `factory lease done`, by its TTL, or by the tick once the run's chat is over and quiet (`lease-ended`, tick.py).

Only under the Nhịp scheduler (FACTORY_SCHEDULER=nhip): without leases the quiet time would be the only evidence. The
builder is gone when all of these hold; anything that cannot be read leaves the issue as it is:
- the factory claimed it: the run log has a `claimed` line for it from the lane's station, and that claim has not already
  ended in a PR or a recovery (an issue moved to `building` by a person is never touched);
- no lease of the lane's stations exists (a station whose run is live holds one; without the Nhịp scheduler there is none);
- nothing moved for QUIET: not the claim, a run-log line of its workspace, the workspace's HEAD commit or a changed file.
  After the computer was off, QUIET counts from its return (awake.py, #228), so a builder that Orca brings back keeps its issue.

Recovery, under the lane's claim lock: an issue whose branch already has an open PR is left alone (that PR's own flow
owns it). When the issue's branch is on origin, its HEAD passed the gate (run log) and `open-pr`'s own checks pass, it
opens the PR as the builder would have; otherwise the issue goes back to `ready` (its `builder:` and `routed:` flags stay).
Either way the issue gets its comment first, then the run-log line; the branch on origin is kept; last, the dead workspace
goes through `factory cleanup`, which keeps one with uncommitted or unpushed work; a kept one lets go of the branch. A PR
left half-made (opened, but never moved to a stage) is finished on the next pass.

A sent-back PR is judged by the same rules, from its `claimed-rework` line. It keeps its branch, flags and reviews, and its
issue stays at `building`, as after a send-back. It is left alone while its issue is at another stage: a builder that gives
up moves only the issue, to `needs-human`, and the PR waits at `building` for the answer. The stage of a closed issue, or of a
pull request the branch names, counts only when it is `needs-human`: a verdict does not move those (#193).
"""
from __future__ import annotations

import io
from datetime import datetime, timedelta, timezone
from pathlib import Path

from factory import awake, cleanup, host, lease, runlog
from factory.context import Context
from factory.errors import Die
from factory.orca import Orca
from factory.ports import Change, Forge, Item, ItemId, Refused, Tracker, item_of

from . import open_pr
from .verdict import WITH_NAVIGATOR

QUIET = timedelta(minutes=45)
_TIME = "%Y-%m-%dT%H:%M:%SZ"


def _when(text: str) -> datetime | None:
	try:
		return datetime.strptime(text, _TIME).replace(tzinfo=timezone.utc)
	except (TypeError, ValueError):
		return None


def _claim(ctx: Context, lane: str, id: str) -> dict | None:
	"""The run log's newest `claimed` line for the issue from the lane's station; None when there is none or that claim is
	over: the issue was recovered since, or the claim's workspace opened its PR."""
	found = None
	for r in runlog.read(ctx):
		if r.get("station") != f"builder-{lane}":
			continue
		if r.get("ref") == f"issue#{id}" and r.get("result") in ("claimed", "recovered", "recovered-pr"):
			found = r if r["result"] == "claimed" else None
		elif found and r.get("result") == "opened" and r.get("ws") and r.get("ws") == found.get("ws"):
			found = None
	return found


def _rework_claim(ctx: Context, lane: str, pr: str) -> dict | None:
	"""The run log's newest `claimed-rework` line for the PR; None when there is none, it is another lane's, or that claim is
	over: since then the PR was opened again, recovered, moved by hand (`factory stage`) or given up by `factory cannot-join`,
	which leaves it at `building` when GitHub refuses the move (#369)."""
	found = None
	for r in runlog.read(ctx):
		if r.get("ref") != f"pr#{pr}":
			continue
		if r.get("result") == "claimed-rework":
			found = r
		elif r.get("result") in ("opened", "recovered", "stuck", WITH_NAVIGATOR) or r.get("station") == "stage":
			found = None
	return found if found and found.get("station") == f"builder-{lane}" else None


def _lease_held(ctx: Context, lane: str) -> bool:
	"""True when a station of the lane holds a lease, or one whose row lost its key in the program's table (its section may be
	unknown). A table that cannot be read recovers nothing, and says so in errors.log too: the tick drops a precheck's stderr."""
	try:
		table = ctx.stations()
	except (OSError, ValueError) as e:
		why = f"recovery of lane {lane} stopped: the station table {ctx.table_file.as_posix()} cannot be read: {e}"
		ctx.log_error(f"factory has-work: {why}")
		raise Die(why) from e
	keys = [st.key for st in table.stations if st.section == f"builder-{lane}"] + [d.key for d in table.dropped]
	return any(lease.read(ctx.state_dir, k) is not None for k in keys)


def _workspace(ctx: Context, lane: str, id: str, claim: dict) -> Path | None:
	"""The dead run's worktree: the one the claim line names, else a bot-builder-<lane>-* on the issue's branch. Raises
	GitError when git cannot list the worktrees."""
	host.git(ctx.repo_root, "worktree", "list", check=True)  # bot_worktrees reads a failure as "none"
	for d in cleanup.bot_worktrees(ctx.repo_root):  # git lists every worktree of the repo from any one of them
		if d.name == claim.get("ws") or (d.name.startswith(f"bot-builder-{lane}-") and _on_branch(d, id)):
			return d
	return None


def _on_branch(ws: Path, id: str) -> bool:
	"""True when the workspace has a `factory/<id>-…` branch checked out."""
	return host.git(ws, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip().startswith(f"factory/{id}-")


def _last_move(ctx: Context, claim: dict, ws: Path | None) -> datetime | None:
	"""The newest sign of life: the claim, a run-log line of the workspace, its HEAD commit, a changed file in it. None
	when the claim's time cannot be read."""
	last = _when(claim.get("time") or "")
	if last is None or ws is None:
		return last
	times = [last]
	times += [t for r in runlog.read(ctx) if r.get("ws") == ws.name and (t := _when(r.get("time") or ""))]
	commit = host.git(ws, "log", "-1", "--format=%ct").stdout.strip()
	if commit.isdigit():
		times.append(datetime.fromtimestamp(int(commit), timezone.utc))
	for name in host.git(ws, "status", "--porcelain", "-z", "--no-renames", "--untracked-files=all", check=True).stdout.split("\0")[:-1]:
		try:
			times.append(datetime.fromtimestamp((ws / name[3:]).stat().st_mtime, timezone.utc))
		except OSError:  # deleted files leave no time
			pass
	return max(times)


def gone(ctx: Context, lane: str, id: str, now: datetime) -> str:
	"""Why the builder of claimed issue `id` is gone, or "" when it may be alive or the factory did not claim the issue."""
	return _gone(ctx, lane, id, _claim(ctx, lane, id), now)


def _gone(ctx: Context, lane: str, id: str, claim: dict | None, now: datetime) -> str:
	"""`gone` for the claim of issue `id` or of its PR."""
	if claim is None or _lease_held(ctx, lane):
		return ""
	ws = _workspace(ctx, lane, id, claim)
	last = _last_move(ctx, claim, ws)
	if last is None:
		return ""
	back = datetime.fromtimestamp(awake.back(ctx.state_dir, int(now.timestamp())), timezone.utc)
	if now - max(last, back) < QUIET:
		return ""
	where = f"its workspace {ws.name}" if ws else "no workspace on its branch"
	return (f"no run of builder-{lane} holds a lease, and nothing moved since {last:{_TIME}} "
		f"({int((now - last).total_seconds() // 60)} minutes: claim, run log, {where})")


def _pushed(ctx: Context, id: str) -> tuple[str, str]:
	"""(branch, sha) of the issue's only `factory/<id>-*` branch on origin; ("", "") for none or several. Raises GitError
	when origin cannot be read; --prune, or a branch deleted there still counts as pushed."""
	host.git(ctx.repo_root, "fetch", "-q", "--prune", "origin", check=True)
	r = host.git(ctx.repo_root, "for-each-ref", "--format=%(refname:strip=3) %(objectname)", f"refs/remotes/origin/factory/{id}-*")
	refs = [line.split() for line in r.stdout.splitlines() if line.strip()]
	return (refs[0][0], refs[0][1]) if r.returncode == 0 and len(refs) == 1 else ("", "")


def _gate_passed(ctx: Context, sha: str) -> bool:
	return any(r.get("station") == "gate" and r.get("ref") == sha and r.get("result") == "pass" for r in runlog.read(ctx))


def _drop_workspace(ctx: Context, orca: Orca, ws: Path, id: str) -> None:
	"""Remove the dead workspace through `factory cleanup`, best effort: the issue has already moved. One kept for its
	unsaved work lets go of the issue's branch."""
	try:
		cleanup.run(ctx, [ws.as_posix()], main=ctx.repo_root, out=io.StringIO(), err=io.StringIO(), orca=orca,
			patient=False)
	except Exception as e:  # noqa: BLE001 best effort, logged
		ctx.log_error(f"factory has-work: could not clean up {ws.as_posix()}: {type(e).__name__}: {e}")
	if ws.exists():
		branches = host.git(ctx.repo_root, "for-each-ref", "--format=%(refname:short)", f"refs/heads/factory/{id}-*")
		for branch in branches.stdout.split():
			_free_branch(ctx, ws, branch)


def _free_branch(ctx: Context, ws: Path, branch: str) -> None:
	"""Make the kept workspace let go of the branch, pushed or not, so the next claim can check it out. Its files and open
	conflicts stay, also in the middle of a merge or a rebase (#369). The branch goes back to what was pushed: `gh pr checkout`
	would hand the next builder the commits that were not."""
	if host.git(ws, "branch", "-f", branch, branch).returncode == 0:  # git refuses this for a branch in use
		return
	host.git(ws, "rebase", "--quit")  # fails when there is no rebase
	try:
		host.git(ws, "update-ref", "--no-deref", "HEAD", "HEAD", check=True)  # `git switch --detach` refuses in a merge
		pushed = host.git(ws, "rev-parse", "-q", "--verify", f"refs/remotes/origin/{branch}").returncode == 0
		host.git(ws, "branch", "-f", branch, f"origin/{branch}" if pushed else branch, check=True)
	except host.GitError as e:
		ctx.log_error(f"factory has-work: could not free the branch {branch} from {ws.as_posix()}: {e}")


def _recover(ctx: Context, tracker: Tracker, forge: Forge, orca: Orca, lane: str, item: Item, why: str) -> bool:
	"""Open the issue's PR, or send it back to ready. False when an open PR at a stage is already on its branch: nothing is
	done."""
	claim = _claim(ctx, lane, item.id) or {}
	ws = _workspace(ctx, lane, item.id, claim)
	branch, sha = _pushed(ctx, item.id)
	change = forge.find_open(branch) if branch else None
	if change and change.stages:
		return False
	pr, not_pr = "", ""
	if not sha:
		not_pr = "no single branch of it on origin"
	elif not _gate_passed(ctx, sha):
		not_pr = f"the gate never passed on {branch}'s HEAD {sha[:12]}"
	else:
		try:
			pr = open_pr.open_pr(ctx, tracker, forge, item.id, ctx.repo_root, branch, sha)
		except Die as e:
			not_pr = str(e)
		except Refused as e:
			if forge.find_open(branch):  # half-made: the next pass finishes it
				raise
			not_pr = str(e)
	head = f"🩺 Builder·{lane} claimed this at {claim.get('time', '?')} and is gone: {why}."
	if pr:
		did = f"Its branch `{branch}` passed the gate on {sha[:12]}, so the factory finished the run and opened PR #{pr}."
	else:
		kept = f" The branch `{branch}` is kept on origin; the next build continues from it." if branch else ""
		did = f"Back to **ready** (could not open the PR: {not_pr}).{kept}"
	place = f" Its workspace {ws.name} goes through `factory cleanup`, which keeps unsaved work." if ws else ""
	tracker.comment(item.id, f"{head}\n\n{did}{place}")
	if not pr:
		tracker.set_stage(item.id, "ready")
	runlog.append(ctx, f"builder-{lane}", f"issue#{item.id}", "recovered-pr" if pr else "recovered", "0",
		f"PR #{pr}; {why}" if pr else why)
	if ws:
		_drop_workspace(ctx, orca, ws, item.id)
	return True


def recover(ctx: Context, tracker: Tracker, forge: Forge, lane: str, building: list[Item], *,
		now: datetime | None = None, orca: Orca | None = None) -> int:
	"""Recover each of the lane's `building` issues whose builder is gone; returns how many left `building`."""
	if ctx.cfg.get("FACTORY_SCHEDULER") != "nhip":
		return 0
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
			if why and _recover(ctx, tracker, forge, orca, lane, fresh, why):
				done += 1
	return done


def _rework_gone(ctx: Context, tracker: Tracker, lane: str, change: Change, now: datetime) -> str:
	"""Why the builder of a sent-back PR is gone, or "" when the PR must stay as it is."""
	if change.state != "open" or change.stages != {"building"}:
		return ""
	item = _item(change)
	why = _gone(ctx, lane, item, _rework_claim(ctx, lane, change.id), now)
	if not why or not item:
		return why
	found = tracker.get(ItemId(item))
	if "needs-human" in found.stages:
		return ""
	moves_alone = not found.open or found.is_change  # a verdict left it at its stage (#193)
	return why if moves_alone or "building" in found.stages else ""


def _item(change: Change) -> str:
	return item_of(change) or ""


def _send_back(ctx: Context, forge: Forge, orca: Orca, lane: str, change: Change, why: str) -> None:
	"""Move a sent-back PR whose builder is gone to rework, in the same order as `_recover`."""
	claim = _rework_claim(ctx, lane, change.id) or {}
	ws = _workspace(ctx, lane, _item(change), claim)
	place = f" Its workspace {ws.name} goes through `factory cleanup`, which keeps unsaved work." if ws else ""
	forge.comment(change.id, f"🩺 Builder·{lane} claimed this at {claim.get('time', '?')} and is gone: {why}.\n\n"
		f"Back to **rework**, not counted as a return. The next build continues from the commits pushed to `{change.branch}`.{place}")
	forge.set_stage(change.id, "rework")
	runlog.append(ctx, f"builder-{lane}", f"pr#{change.id}", "recovered", "0", why)
	if ws:
		_drop_workspace(ctx, orca, ws, _item(change))


def recover_rework(ctx: Context, tracker: Tracker, forge: Forge, lane: str, *,
		now: datetime | None = None, orca: Orca | None = None) -> int:
	"""Send each of the lane's sent-back PRs whose builder is gone back to rework; returns how many."""
	if (ctx.cfg.get("FACTORY_SCHEDULER") or "nhip") != "nhip":
		return 0
	now = now or datetime.now(timezone.utc)
	dead = [c for c in forge.query("building", [f"builder:{lane}"]) if _rework_gone(ctx, tracker, lane, c, now)]
	if not dead:
		return 0
	done = 0
	with host.lock(ctx.state_dir / f"claim-{lane}.lock", 30) as held:
		if not held:
			return 0
		orca = orca or Orca()
		for change in dead:
			fresh = forge.get(change.id)
			why = _rework_gone(ctx, tracker, lane, fresh, now)
			if why:
				_send_back(ctx, forge, orca, lane, fresh, why)
				done += 1
	return done
