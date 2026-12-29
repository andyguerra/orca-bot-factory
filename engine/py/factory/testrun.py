"""test: the factory's Python tests, each file in a process of its own, several files at a time (#247)."""
from __future__ import annotations

import fnmatch
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

from . import host

RUN_PY = Path(__file__).resolve().parent.parent / "run.py"


def files_at_once() -> int:
	return min(8, os.cpu_count() or 1)


def run(tests: Path, pattern: str, stream=None) -> int:
	"""Runs the tests; the last line names every failed one, so a caller keeping only the tail still knows which (#16)."""
	stream = stream or sys.stderr
	files = sorted(n for n in os.listdir(tests) if n.endswith(".py") and fnmatch.fnmatch(n, pattern))
	waiting = list(files)
	started: dict[str, subprocess.Popen | OSError] = {}
	ran, failed = 0, []
	tmp = Path(tempfile.mkdtemp(prefix="factory-test-"))
	try:
		for name in files:
			while name not in started or _running(started[name]):
				while waiting and sum(map(_running, started.values())) < files_at_once():
					n = waiting.pop(0)
					started[n] = _start(tests, n, tmp)
				time.sleep(0.05)
			file_ran, file_failed = _report(name, started[name], tmp, stream)
			ran += file_ran
			failed += file_failed
	finally:
		for p in started.values():
			if not isinstance(p, OSError) and _running(p):
				host.kill_tree(p.pid)
				p.wait()
		shutil.rmtree(tmp, ignore_errors=True)
	if failed:
		print(f"factory test: {len(failed)} failed: {', '.join(failed)}", file=stream)
	elif not ran:
		print(f"factory test: no test ran for {pattern}", file=stream)
	return 0 if ran and not failed else 1


def _start(tests: Path, name: str, tmp: Path) -> subprocess.Popen | OSError:
	"""Its output goes to a file: a pipe would stay open for as long as anything a test left running holds it."""
	try:
		with open(tmp / f"{name}.out", "wb") as out:
			return subprocess.Popen([sys.executable, "-I", str(RUN_PY), "test", "--file", str(tests), name, str(tmp / f"{name}.json"),
				str(os.getpid())], stdin=subprocess.DEVNULL, stdout=out, stderr=out, start_new_session=not host.WINDOWS,
				env={**os.environ, "FACTORY_HOME": str(tmp / "home")})  # no such folder: no test reads the owner's settings
	except OSError as e:
		return e


def _running(p: subprocess.Popen | OSError) -> bool:
	return not isinstance(p, OSError) and p.poll() is None


def _report(name: str, p: subprocess.Popen | OSError, tmp: Path, stream) -> tuple[int, list[str]]:
	"""Shows what the file's process wrote; returns how many tests it ran and what failed."""
	ran, failed, died = 0, [], ""
	if isinstance(p, OSError):
		died = f"{name}: its process did not start: {p}"
	else:
		text = (tmp / f"{name}.out").read_text(encoding="utf-8", errors="replace")
		stream.write(text if text.endswith("\n") or not text else text + "\n")
		try:
			ran, failed = json.loads((tmp / f"{name}.json").read_text(encoding="utf-8"))
		except (OSError, ValueError):
			died = f"{name}: its process ended with exit code {p.returncode} before its tests did"
		else:
			if p.returncode != 0 and not failed:
				died = f"{name}: its process ended with exit code {p.returncode}"
	if died:
		print(f"ERROR: {died}", file=stream)
		failed = [died]
	return ran, failed


def run_file(tests: Path, name: str, result_file: Path, runner_pid: int) -> int:
	"""The process of one file: writes how many tests ran and what failed to `result_file`, and ends when `runner_pid` does."""
	threading.Thread(target=_end_with, args=(runner_pid,), daemon=True).start()
	stdout = sys.stdout
	suite = unittest.defaultTestLoader.discover(str(tests), pattern=name, top_level_dir=str(tests))
	result = unittest.TextTestRunner(stream=sys.stderr, verbosity=2).run(suite)
	failed = [t.id() for t, _ in result.failures + result.errors] + [t.id() for t in result.unexpectedSuccesses]
	if sys.stdout is not stdout:
		failed.append(f"{name}: a test left sys.stdout replaced")
	result_file.write_text(json.dumps([result.testsRun, failed]), encoding="utf-8")
	return 1 if failed else 0


def _end_with(runner_pid: int) -> None:
	host.wait_for_exit_of_parent(runner_pid)
	host.kill_tree(os.getpid())
