"""open-pr <item>: opens the PR (or sends an existing PR back to review, its description rewritten). Requires a green gate on HEAD.

The builder writes a reader summary to <state folder>/summary-<item>.md before calling it, with its `Needs:` line (needs.py)
and its `Checked:` line: what a fresh helper found in the diff and what was done about it (#234).
Prints PR=<id>.
"""
from __future__ import annotations

import re
from pathlib import Path

from factory import host, runlog
from factory.context import Context
from factory.errors import Die, Usage
from factory.ports import CheckState, Forge, ItemId, Tracker, branch_item

from . import lane as lanes
from . import changelog, needs, worktree, ws

# A closing word and the issue numbers after it: GitHub also closes the later ones of a comma list ("fixes #3, #13").
CLOSING = re.compile(r"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?):?\s*(#\d+(?:\s*,\s*#\d+)*)", re.IGNORECASE)
CHECKED_FORMAT = "Checked: <what the helper found> → <what was done>"
CHECKED_BY_HAND = "Checked: no helper (<why>), read it myself: <what you found> → <what was done>"
CHECKED = re.compile(rf"^(?!(?:{re.escape(CHECKED_FORMAT)}|{re.escape(CHECKED_BY_HAND)})\s*$)"  # a placeholder is no answer (#278)
	r"Checked: (?:(?:no helper \(\S.*\), read it myself: )?nothing found\b|[^\s→].* → \S)", re.M)


def _summary_file(ctx: Context, item: str) -> Path:
	return ctx.state_dir / f"summary-{item}.md"


def _summary(ctx: Context, item: str) -> str:
	path = _summary_file(ctx, item)
	try:
		text = path.read_text(encoding="utf-8", errors="replace").rstrip("\n")
	except OSError:
		text = ""
	needs.require(text, str(path))
	if not CHECKED.search(text):
		raise Die(f"{path} has no `{CHECKED_FORMAT}` line (or `Checked: nothing found`; when the helper failed, "
			f"`{CHECKED_BY_HAND}`), filled in, in these letters, with nothing before `Checked: `, no list dash and no bold: "
			"PLAYBOOK §Builder step 7a. Nothing written.")
	others = [n for n in dict.fromkeys(re.findall(r"\d+", " ".join(CLOSING.findall(text)))) if n != item]
	if others:  # ship asks GitHub for the real list; refusing here spares a review and QA round
		raise Die(f"{path} has a closing word before {', '.join('#' + n for n in others)}, which GitHub would close with item {item} "
			f"on merge: use other words, such as \"issue {others[0]}\". Nothing written.")
	return text


def _drop_checked(ctx: Context, item: str) -> None:
	"""Take the `Checked:` line out of the summary file, which outlives the run: the next round must write its own (#278)."""
	path = _summary_file(ctx, item)
	try:
		host.write_atomic(path, re.sub(r"^Checked: .*\n?", "", path.read_text(encoding="utf-8", errors="replace"), flags=re.M))
	except OSError as e:  # the PR is open: a line left behind must not fail the run
		ctx.log_error(f"factory open-pr: could not take the Checked line out of {path.as_posix()}: {e}")


def open_pr(ctx: Context, tracker: Tracker, forge: Forge, item_id: str, repo: Path, branch: str, sha: str) -> str:
	"""Open the change for `branch`, whose HEAD is `sha` in the checkout `repo` (or take the one already open), and move it
	and its item to review."""
	if forge.check(sha) != CheckState.SUCCESS:
		raise Die(f"gate not green on {sha}; run factory gate")
	if branch_item(branch) != item_id:  # claim names the branch; opening it for another item would close that item on merge
		raise Die(f"branch {branch} is not item {item_id}'s branch (factory/{item_id}-…); no PR opened")
	item = tracker.get(ItemId(item_id))
	lane = lanes.lane_of(item.flags)
	summary = _summary(ctx, item.id)
	why = changelog.missing(repo, f"origin/{worktree.base(ctx)}", sha, summary, item.id)
	if why:
		raise Die(f"{why}. No PR opened.")
	context = ctx.cfg.get("FACTORY_STATUS_CONTEXT") or "factory/checks"
	body = f"{summary}\n\n---\nBuilder·{lane} · gate `{context}` green on {sha[:12]}"
	found = forge.find_open(branch)
	if found:  # a rework, or a PR escalate opened: the description is the summary of this round
		pr = found.id
		forge.update_body(pr, body, item.id)
	else:
		pr = forge.open(branch, worktree.base(ctx), item.title, body, item.id, [f"builder:{lane}"])
	size = lanes.size_of(item.flags)
	if size:
		forge.set_flags(pr, add=[size])
	forge.set_stage(pr, "review")
	tracker.set_stage(item.id, "review")
	runlog.append(ctx, f"builder-{lane}", f"pr#{pr}", "opened")
	_drop_checked(ctx, item.id)  # last: a run that stops before this can call open-pr again
	return pr


def run(ctx: Context, tracker: Tracker, forge: Forge, args: list[str]) -> int:
	if len(args) != 1 or not args[0]:
		raise Usage("open-pr <item>")
	repo = worktree.top()
	pr = open_pr(ctx, tracker, forge, args[0], repo, worktree.branch(repo), worktree.head(repo))
	print(f"PR={pr}", flush=True)
	ws.show(ctx, tracker, forge, "review", args[0], pr)
	return 0
