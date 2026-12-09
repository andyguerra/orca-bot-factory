"""What differs between macOS, Linux and Windows: where programs live, file locks, atomic writes, folder links."""
from __future__ import annotations

import contextlib
import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Iterator

WINDOWS = os.name == "nt"


def native_path(p: str) -> str:
	"""On Windows, turn a Git Bash path (/d/repo, /cygdrive/d/repo) into D:/repo. Elsewhere, return it unchanged."""
	if not WINDOWS:
		return p
	m = re.match(r"^/(?:cygdrive/)?([a-zA-Z])(/.*)?$", p)
	return f"{m.group(1).upper()}:{m.group(2) or '/'}" if m else p


def find_bash() -> str:
	"""The bash that runs the factory's shell scripts. On Windows that is Git for Windows' bash.exe, never
	C:\\Windows\\System32\\bash.exe, which starts WSL and is first on PATH when Orca runs a precheck."""
	if os.environ.get("FACTORY_BASH"):
		return os.environ["FACTORY_BASH"]
	if not WINDOWS:
		return shutil.which("bash") or "/bin/bash"
	candidates = []
	git = shutil.which("git")
	if git:  # ...\Git\cmd\git.exe or ...\Git\mingw64\bin\git.exe → ...\Git\bin\bash.exe
		for up in (Path(git).parent.parent, Path(git).parent.parent.parent):
			candidates.append(up / "bin" / "bash.exe")
	for root in (os.environ.get("ProgramFiles"), os.environ.get("ProgramW6432"), os.environ.get("LOCALAPPDATA")):
		if root:
			candidates += [Path(root) / "Git" / "bin" / "bash.exe", Path(root) / "Programs" / "Git" / "bin" / "bash.exe"]
	for c in candidates:
		if c.is_file():
			return str(c)
	raise RuntimeError("Git for Windows' bash.exe not found; install Git for Windows or set FACTORY_BASH")


def find_orca() -> str:
	"""The orca command: ORCA if set, else the one on PATH, else the copy inside the installed app."""
	if os.environ.get("ORCA"):
		return os.environ["ORCA"]
	found = shutil.which("orca")
	if found:
		return found
	if WINDOWS:
		return str(Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "orca" / "resources" / "bin" / "orca.exe")
	return "/Applications/Orca.app/Contents/Resources/bin/orca"


def run_bash(script: str | Path, *args: str, cwd: str | Path | None = None, timeout: float | None = None) -> subprocess.CompletedProcess:
	"""Run one of the factory's shell scripts with the right bash, capturing its output as text."""
	return subprocess.run([find_bash(), str(script), *args], cwd=cwd, capture_output=True, text=True,
		encoding="utf-8", errors="replace", timeout=timeout)


def write_atomic(path: Path, text: str) -> None:
	"""Write a whole file so a reader never sees half of it: a temporary file, then a rename over the old one."""
	tmp = path.with_name(f"{path.name}.tmp.{os.getpid()}")
	tmp.write_text(text, encoding="utf-8", newline="\n")
	os.replace(tmp, path)


@contextlib.contextmanager
def lock(path: Path, wait: float = 0) -> Iterator[bool]:
	"""Hold an exclusive lock on `path` for the block; yields False when another process still holds it after `wait`
	seconds. The operating system drops the lock when the process dies, so a crash leaves no stale lock. The file stays."""
	path.parent.mkdir(parents=True, exist_ok=True)
	f = open(path, "a+b")
	held = False
	try:
		deadline = time.monotonic() + wait
		while True:
			try:
				_try_lock(f)
				held = True
				break
			except OSError:
				if time.monotonic() >= deadline:
					break
				time.sleep(0.2)
		yield held
	finally:
		if held:
			_unlock(f)
		f.close()


if WINDOWS:
	import msvcrt

	def _try_lock(f) -> None:
		f.seek(0)
		msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)

	def _unlock(f) -> None:
		f.seek(0)
		msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
else:
	import fcntl

	def _try_lock(f) -> None:
		fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

	def _unlock(f) -> None:
		fcntl.flock(f.fileno(), fcntl.LOCK_UN)


def link_dir(target: Path, link: Path) -> None:
	"""Make `link` point at the folder `target`: a symlink, or on Windows a junction, which needs no admin rights
	or Developer Mode. Removing the link never removes what it points at."""
	if not WINDOWS:
		os.symlink(target, link)
		return
	import _winapi
	_winapi.CreateJunction(str(target), str(link))
