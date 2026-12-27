"""liaison-feed: the data Jared works from, as JSON on stdout: changes merged since his last update (with the QA report of
each), work in progress, marketing feedback not yet triaged, and new comments on the liaison thread.

`since` is the time `liaison-post` last marked (`jared-last`), else seven days back. A change is `{number, title, body,
mergedAt, labels, url}` with `number` the change's id and `labels` the names of its labels other than its stage; an item
is `{number, title, body, labels, url}` likewise.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta

from factory import clock
from factory.context import Context
from factory.errors import Usage
from factory.ports import Change, Comment, Forge, Item, Tracker, verdicts_in

IN_PROGRESS = ("building", "review", "qa", "approved")
FEEDBACK = "from:marketing"
TRIAGED = "liaison:triaged"
OWN_COMMENT = "<!-- jared -->"  # what liaison-post puts first in each of Jared's comments


def since_mark(ctx: Context, now: datetime) -> str:
	try:
		text = (ctx.state_dir / "jared-last").read_text(encoding="utf-8").strip()
	except FileNotFoundError:
		text = ""
	return text or clock.stamp(now - timedelta(days=7))


def _item(i: Item) -> dict:
	return {"number": i.id, "title": i.title, "body": i.body, "labels": sorted(i.flags), "url": i.url}


def _change(c: Change) -> dict:
	return {"number": c.id, "title": c.title, "body": c.body, "mergedAt": c.merged_at, "labels": sorted(c.flags), "url": c.url}


def _last_qa(comments: list[Comment]) -> str:
	reports = [v.body for v in verdicts_in(comments) if v.station == "qa"]
	return reports[-1] if reports else ""


def feed(ctx: Context, tracker: Tracker, forge: Forge, now: datetime) -> dict:
	since = since_mark(ctx, now)
	merged = forge.merged_since(since)
	working = {i.id: i for stage in IN_PROGRESS for i in tracker.query(stage, trusted_only=False)}
	feedback = [i for i in tracker.query(None, [FEEDBACK], trusted_only=False) if TRIAGED not in i.flags]
	thread = tracker.thread("liaison")
	talk = tracker.comments(thread, since) if thread else []
	return {
		"since": since,
		"shipped": [_change(c) for c in merged],
		"qa_reports": [{"number": c.id, "qa": _last_qa(forge.comments(c.id))} for c in merged],
		"in_progress": [{"number": i.id, "title": i.title} for i in sorted(working.values(), key=lambda i: (i.created_at, i.id))],
		"marketing_feedback_issues": [_item(i) for i in feedback],
		"marketing_comments_on_liaison_issue": [{"author": c.author, "body": c.body, "createdAt": c.created_at, "url": c.url, "trusted": c.trusted}
			for c in talk if c.created_at > since and OWN_COMMENT not in c.body],
	}


def run(ctx: Context, tracker: Tracker, forge: Forge, args: list[str], now: datetime | None = None) -> int:
	if args:
		raise Usage("liaison-feed")
	print(json.dumps(feed(ctx, tracker, forge, now or clock.now()), ensure_ascii=False, indent=2))
	return 0
