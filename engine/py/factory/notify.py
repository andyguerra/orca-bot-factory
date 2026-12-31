"""notify "<title>" "<text>": a desktop alert with sound for what waits on the owner. A bot's run is an Orca chat, and a
chat's finished turn only marks its tab unread, with no system notification or sound
(docs/site/content/docs/notifications.mdx in stablyai/orca). The alert never fails the caller: when it cannot be shown,
the reason goes to stderr and the exit code is still 0."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from xml.sax.saxutils import escape

from . import orca as orcas, owed
from .context import Context
from .errors import Usage
from .ports import Change, Tracker, Unverified, branch_item

SCRIPT = Path(__file__).resolve().parent.parent.parent / "bin" / "notify.ps1"  # factory/py/factory → factory/bin
QUOTES = {'"': "&quot;", "'": "&apos;"}


def toast_xml(title: str, text: str) -> str:
	"""A Windows reminder toast: it stays until dismissed and plays the reminder sound."""
	title, text = escape(title, QUOTES), escape(text, QUOTES)
	return (f"<toast scenario='reminder'><visual><binding template='ToastGeneric'><text>{title}</text><text>{text}</text>"
		"</binding></visual><actions><action content='Dismiss' arguments='dismiss' activationType='system'/></actions>"
		"<audio src='ms-winsoundevent:Notification.Reminder'/></toast>")


def call(platform: str, title: str, text: str) -> list[str]:
	"""The program and arguments that show the alert. Title and text are arguments of their own, never spliced into a
	script; the only markup they enter (the toast's XML, notify-send's body) gets them escaped."""
	if platform == "win32":
		return ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(SCRIPT), "-Xml", toast_xml(title, text)]
	if platform == "darwin":
		return ["osascript", "-e", "on run argv",
			"-e", 'display notification (item 2 of argv) with title (item 1 of argv) sound name "Glass"', "-e", "end run",
			title, text]
	return ["notify-send", "--urgency=critical", "--hint=string:sound-name:message-new-instant", "--", title, escape(text)]


def show(title: str, text: str, platform: str = sys.platform, runner=None, timeout: float = 60) -> str:
	"""Show the alert; "" when it was shown, else why not."""
	cmd = call(platform, title, text)
	try:
		r = (runner or subprocess.run)(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
	except (OSError, subprocess.SubprocessError) as e:
		return f"no alert shown: {e}"
	return f"no alert shown: {cmd[0]} exited {r.returncode}: {(r.stderr or r.stdout).strip()}" if r.returncode else ""


def run(args: list[str], platform: str = sys.platform, runner=subprocess.run) -> int:
	if len(args) != 2:
		raise Usage('notify "<title>" "<text>"')
	why = show(args[0], args[1], platform, runner)
	if why:
		print(f"factory: notify: {why}", file=sys.stderr)
	return 0


def needs_human(ctx: Context, ref: str, number: str, reason: str, runner=None, *, link: str = "", title: str = "", ask: str = "",
		orca=None) -> None:
	"""The alert for a move of `ref` (pr#<id> or issue#<id>) to needs-human. Every engine move to needs-human sends it
	itself, so no bot has to remember. With the work's `link`, the calling bot's card in Orca also gets the Needs you flag,
	which stays until the owner answers (#41); a flag Orca does not take, as from a command outside a bot's chat, is owed
	(owed.py). `ask`: a question on the flag that the owner answers with a button; `owner_answers` reads the answer."""
	reason = reason or "(no reason given)"
	run([f"needs-human: #{number}", reason], runner=runner or subprocess.run)
	if link:
		title = title or f"#{number}"
		if orcas.raise_needs_you(orca or orcas.Orca(), link, title, reason, ask):
			owed.drop(ctx, link)
		else:
			owed.owe(ctx, ref, link, title, reason, ask)


def owner_answers(link: str, ask: str, orca=None) -> list[str]:
	"""The owner's own answers to the question `ask` about the work at `link`, oldest first; raises Unverified."""
	return (orca or orcas.Orca()).owner_answers(link, ask)


def left_needs_human(ctx: Context, link: str, stage: str, orca=None) -> None:
	"""The work at `link` moved out of needs-human to `stage`: take its Needs you flag down, owed or raised."""
	owed.drop(ctx, link)
	orcas.close_needs_you(orca or orcas.Orca(), link, stage)


def hand_over(bot: str, subject: str, body: str, orca=None) -> str:
	"""Hand `bot` a job by message; "" when it was sent, else why not, for the caller to log and to alert the owner instead."""
	return (orca or orcas.Orca()).hand_over(bot, subject, body)


def left_idea(link: str, stage: str, orca=None) -> None:
	"""The proposal at `link` moved out of idea to `stage`: take its Approve item down (#125)."""
	orcas.close_approvals(orca or orcas.Orca(), link, f"Decided: the issue moved to {stage}.")


def sweep_approvals(decided, orca=None) -> None:
	"""Take down the Approve items whose proposal `decided(link)` says was decided, on GitHub or anywhere."""
	orcas.sweep_approvals(orca or orcas.Orca(), decided)


def own_work(change: Change) -> tuple[str, str]:
	"""The link and title of a change's own flag: for a change whose item is missing or not to be trusted (#104)."""
	return change.url, f"PR #{change.id}: {change.title}"


def work_of(tracker: Tracker, change: Change) -> tuple[str, str]:
	"""The link and title a change's flag is keyed on: its item's (the one its branch names), when it has one, so a move of
	the issue and a verdict on its PR find the same flag; else the change's own."""
	item_id = branch_item(change.branch)
	if item_id:
		try:
			item = tracker.get(item_id)
			return item.url, f"#{item.id}: {item.title}"
		except Unverified:
			pass
	return own_work(change)
