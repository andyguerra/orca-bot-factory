"""notify "<title>" "<text>": a desktop alert with sound for what waits on the owner. A bot's run is an Orca chat, and a
chat's finished turn only marks its tab unread, with no system notification or sound
(docs/site/content/docs/notifications.mdx in stablyai/orca). The alert never fails the caller: when it cannot be shown,
the reason goes to stderr and the exit code is still 0."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from xml.sax.saxutils import escape

from .errors import Usage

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


def run(args: list[str], platform: str = sys.platform, runner=subprocess.run) -> int:
	if len(args) != 2:
		raise Usage('notify "<title>" "<text>"')
	cmd = call(platform, *args)
	try:
		r = runner(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
	except (OSError, subprocess.SubprocessError) as e:
		print(f"factory: notify: no alert shown: {e}", file=sys.stderr)
		return 0
	if r.returncode:
		print(f"factory: notify: no alert shown: {cmd[0]} exited {r.returncode}: {(r.stderr or r.stdout).strip()}", file=sys.stderr)
	return 0


def needs_human(number: str, reason: str, runner=None) -> None:
	"""The alert for a move to needs-human. Every engine move to needs-human sends it itself, so no bot has to remember."""
	run([f"needs-human: #{number}", reason or "(no reason given)"], runner=runner or subprocess.run)
