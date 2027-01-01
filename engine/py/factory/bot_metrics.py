"""bot-metrics: refresh the numbers of the Bot Metrics plugin and print a short summary a bot can read (#240).

The plugin refreshes ~/.orca/state/bot-metrics/summary.json only while its panel is open, so this runs the installed
plugin's own code (bot_metrics.mjs) and then reads the file, whose format is spec/bot-metrics-summary in the plugin's repo.
Any doubt about the numbers is a refusal: exit 1, one line why, and no number printed."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from . import clock, host
from .errors import Die, Usage
from .orca import Orca

PLUGIN = "ngoclinh93qt.bot-metrics"
SWITCHED_ON = ("running", "idle", "restarting")  # the others: pending (not approved), disabled, errored, invalid
RUNNER = Path(__file__).with_name("bot_metrics.mjs")
REFRESH_TIMEOUT = 75  # seconds: with Orca's 30, under a bot's 2 minutes per command; a first scan of 1 GB of transcripts took 7
SUMMARY = "summary.json"
MAX_STATIONS, MAX_IDEAS = 20, 8  # keep the output under 40 lines
_NO_WINDOW = 0
if host.WINDOWS:
	_NO_WINDOW = subprocess.CREATE_NO_WINDOW


def plugin_main(orca: Orca, data: Path) -> Path:
	"""The main file of the copy Orca runs now, once Orca says the plugin is installed and switched on. Orca loads
	<userData>/plugins/<key>/<content hash>, the hash being the text of the `current` file beside the version folders
	(readInstalledPlugin in src/main/plugins/discovery/plugin-discovery.ts and plugin-current-pointer.ts in
	src/main/plugins/installation, github.com/stablyai/orca). The hash `orca plugin list` shows comes from Orca's lockfile,
	written right after `current` (plugin-install-publication.ts), so the two differ only while an install is under way."""
	plugins, why = orca.plugins()
	if plugins is None:
		raise Die(f"bot-metrics: Orca did not list its plugins: {why}")
	mine = next((p for p in plugins if p.get("pluginKey") == PLUGIN), None)
	if mine is None:
		raise Die(f"bot-metrics: the plugin {PLUGIN} is not installed in Orca")
	if mine.get("status") not in SWITCHED_ON:
		raise Die(f"bot-metrics: the plugin {PLUGIN} is not switched on in Orca (status: {mine.get('status')})")
	folder = data / "plugins" / PLUGIN
	try:
		current = (folder / "current").read_text(encoding="utf-8").strip()
		if not re.fullmatch(r"[0-9a-f]{64}", current) or current != (mine.get("source") or {}).get("contentHash"):
			raise Die(f"bot-metrics: {folder / 'current'} does not name the version Orca lists; is an update under way?")
		main: str = json.loads((folder / current / "orca-plugin.json").read_text(encoding="utf-8"))["main"]
		return folder / current / main
	except (OSError, ValueError, KeyError, TypeError) as e:
		raise Die(f"bot-metrics: cannot read the installed plugin in {folder}: {type(e).__name__}: {e}") from e


def refresh(main: Path, state: Path, timeout: float) -> None:
	"""Run the plugin's scan. When it fails, the plugin's files in `state` are put back as they were: a scan saves its cache
	as it goes. `subprocess.run` is enough: the only program the plugin's scan starts, wsl.exe, ends within 5 seconds."""
	node = shutil.which("node")
	if not node:
		raise Die("bot-metrics: Node.js is not on PATH, and the plugin's code needs it")
	try:
		before = _files(state)
	except OSError as e:
		raise Die(f"bot-metrics: cannot read the plugin's files in {state}: {e}") from e
	try:
		p = subprocess.run([node, str(RUNNER), str(main)], stdin=subprocess.DEVNULL, capture_output=True, text=True,
			encoding="utf-8", errors="replace", timeout=timeout, creationflags=_NO_WINDOW, check=False)
		if p.returncode == 0:
			return
		why = f"the refresh failed: {_line(p.stderr, 300) or f'exit code {p.returncode}'}"
	except subprocess.TimeoutExpired:
		why = f"the refresh took more than {timeout:g} seconds"
	except OSError as e:
		why = f"could not start {node}: {e}"
	try:
		_put_back(state, before)
	except OSError as e:
		why += f"; and could not put back the plugin's files: {e}"
	raise Die(f"bot-metrics: {why}")


def _files(state: Path) -> dict[Path, bytes]:
	"""The plugin's files but summary.json: that one is written whole, after a full scan, so a change to it during a failed
	run is most likely the open panel's own refresh, and must stay."""
	return {f: f.read_bytes() for f in state.iterdir() if f.is_file() and f.name != SUMMARY} if state.is_dir() else {}


def _put_back(state: Path, before: dict[Path, bytes]) -> None:
	now = _files(state)
	for f in now.keys() - before.keys():
		host.delete(f)
	for f, data in before.items():
		if now.get(f) != data:
			host.write_atomic(f, data)


def _line(text: str, limit: int) -> str:
	"""`text` on one line: the plugin's titles and errors are data, and must not look like lines of this command."""
	return " ".join(text.split())[:limit]


def _read(file: Path) -> dict[str, Any]:
	d = json.loads(file.read_text(encoding="utf-8"))
	if not isinstance(d, dict):
		raise ValueError("not a JSON object")
	return d


def _made(d: dict[str, Any]) -> float:
	return _number(d, "generatedAt")


def _number(d: dict[str, Any], key: str) -> float:
	n = d[key]
	if isinstance(n, bool) or not isinstance(n, (int, float)):
		raise ValueError(f"{key} is not a number")
	return n


def summary(d: dict[str, Any]) -> str:
	"""The text to print. KeyError, TypeError, ValueError or AttributeError when the file lacks something it needs."""
	if d["v"] != 1:
		raise ValueError(f"version {d['v']!r}, and this command knows version 1")
	made = datetime.fromtimestamp(_made(d) / 1000, timezone.utc)
	days = int(_number(d, "days"))
	last = made.astimezone().date()  # the plugin counts days in this computer's time zone
	stations = sorted(((_number(d["byStation"], s), _line(s, 40)) for s in d["byStation"]), reverse=True)
	ideas = sorted(((_number(i, "save"), _number(i, "now"), _line(i["title"], 100)) for i in d["optimize"]), reverse=True)
	out = [f"Bot Metrics, refreshed {clock.stamp(made)}",
		f"Days: {last - timedelta(days=days - 1)} to {last} ({days} days, the last one so far)",
		f"Total: {_number(d['totals'], 'tokens'):,.0f} tokens", "", "Tokens per station (chats are in no station):"]
	out += [f"  {n:>15,.0f}  {name}" for n, name in stations[:MAX_STATIONS]] or ["  none"]
	if len(stations) > MAX_STATIONS:
		out.append(f"  and {len(stations) - MAX_STATIONS} smaller ones")
	out += ["", "Largest saving ideas. The savings are rough estimates and can overlap: do not add them up."]
	out += [f"  about {save:,.0f} of {now:,.0f}: {title}" for save, now, title in ideas[:MAX_IDEAS]] or ["  none"]
	if len(ideas) > MAX_IDEAS:
		out.append(f"  and {len(ideas) - MAX_IDEAS} smaller ones")
	return "\n".join(out)


def run(orca: Orca, args: list[str], home: Path, data: Path, timeout: float = REFRESH_TIMEOUT) -> int:
	"""`home` holds the plugin's state folder, `data` is Orca's data folder."""
	if args:
		raise Usage("bot-metrics")
	main = plugin_main(orca, data)
	state = home / ".orca" / "state" / "bot-metrics"
	file = state / SUMMARY
	try:
		old = _made(_read(file))
	except (OSError, ValueError, KeyError):  # none yet, or one that says nothing about its age
		old = 0
	started = time.time() * 1000
	refresh(main, state, timeout)
	try:
		d = _read(file)
	except (OSError, ValueError) as e:
		raise Die(f"bot-metrics: the refresh ended, but {file} cannot be read: {type(e).__name__}: {e}") from e
	try:
		if _made(d) <= old or _made(d) < started:
			raise Die(f"bot-metrics: the refresh ended, but {file} is not newer than before")
		text = summary(d)
	except (KeyError, TypeError, ValueError, AttributeError, OverflowError, OSError) as e:
		raise Die(f"bot-metrics: the format of {file} has changed: {type(e).__name__}: {e}") from e
	print(text)
	return 0
