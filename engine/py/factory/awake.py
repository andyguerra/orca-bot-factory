"""The scheduler's heartbeat, <state>/nhip/awake: {"last", "back"}, epoch seconds. Every tick writes it, so a long gap
between two ticks means the computer was off or asleep, or Orca was closed (#228). `back` is the
first tick after the latest such gap. A limit on a model's run counts from the later of its own start and `back`, so a
run that Orca brings back is not taken for dead. Without the Nhịp scheduler nothing ticks, so there is no file.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Callable

from . import host

GAP = 15 * 60  # seconds; ticks come every 5 minutes, so a shorter gap is a late tick


def _path(state_dir: Path) -> Path:
	return state_dir / "nhip" / "awake"


def back(state_dir: Path, now: int) -> int:
	"""When the computer was last back, 0 for never: `now` when the last heartbeat is itself over GAP old, or when the file
	cannot be read (a power cut can leave it empty), which falls on the side of waiting. Never later than `now`: a tick
	while the clock ran ahead would otherwise hold every lease until that time."""
	try:
		d = json.loads(_path(state_dir).read_text(encoding="utf-8"))
		last, since = int(d["last"]), int(d["back"])
	except FileNotFoundError:
		return 0
	except (OSError, ValueError, TypeError, KeyError, OverflowError):
		return now
	return now if now - last > GAP else min(since, now)


def clear(state_dir: Path) -> None:
	_path(state_dir).unlink(missing_ok=True)


def beat(state_dir: Path, now: int, failed: Callable[[str], None]) -> int:
	"""Record a tick at `now` and return `back`. A heartbeat that cannot be written is told to `failed`, not raised."""
	since = back(state_dir, now)
	try:
		host.write_atomic(_path(state_dir), json.dumps({"last": now, "back": since}, separators=(",", ":")) + "\n")
	except OSError as e:
		failed(f"could not write the heartbeat {_path(state_dir)}: {e}")
	return since
