"""What differs between macOS, Linux and Windows: where programs live, file locks, atomic writes, folder links."""
from __future__ import annotations

import contextlib
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Callable, Iterator, TypeVar

WINDOWS = os.name == "nt"
T = TypeVar("T")


class GitError(RuntimeError):
	pass


class GitTimeout(GitError):
	pass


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


def orca_data_dir() -> Path:
	"""Orca's data folder, by the rule of getDefaultUserDataPath in src/cli/runtime/profile/metadata.ts
	(github.com/stablyai/orca)."""
	if os.environ.get("ORCA_USER_DATA_PATH"):
		return Path(os.environ["ORCA_USER_DATA_PATH"])
	if WINDOWS:
		return Path(os.environ["APPDATA"]) / "orca"
	if sys.platform == "darwin":
		return Path.home() / "Library" / "Application Support" / "orca"
	return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "orca"


def orca_program(exe: str) -> str:
	"""The program to start for the Orca command `exe`. On Windows a batch file stands for the .exe of the same name beside
	it, where Orca installs one (config/electron-builder.config.cjs in github.com/stablyai/orca), and without one it is
	refused with an OSError (GHSA-wmhx-9932-mp65)."""
	name = exe.rstrip(". ")  # Windows drops these from the end of a file name
	if not WINDOWS or not name.lower().endswith((".cmd", ".bat")):
		return exe
	program = Path(shutil.which(name) or name).with_suffix(".exe")
	if not program.is_file():
		raise OSError(f"{exe} is a batch file with no {program.name} beside it, and the factory starts only Orca's own program: "
			"set ORCA to the full path of orca.exe")
	return str(program)


def run_bash(script: str | Path, *args: str, cwd: str | Path | None = None, timeout: float | None = None) -> subprocess.CompletedProcess:
	"""Run one of the factory's shell scripts with the right bash, capturing its output as text."""
	return subprocess.run([find_bash(), str(script), *args], cwd=cwd, capture_output=True, text=True,
		encoding="utf-8", errors="replace", timeout=timeout, check=False)


def kill_tree(pid: int) -> None:
	"""Kill a process and every process it started. On POSIX, start it with `start_new_session`: it must lead its own process group."""
	if WINDOWS:
		subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True, check=False)  # it fails when the process is already gone
	else:
		try:
			os.killpg(pid, signal.SIGKILL)
		except (ProcessLookupError, PermissionError):  # already gone; macOS may say EPERM when only a zombie is left
			pass


def run_limited(cmd: list[str], timeout: float, input: str | None = None, env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
	"""Run `cmd` and capture its output as text. Past `timeout` it and everything it started are killed and
	subprocess.TimeoutExpired is raised: subprocess.run would kill only the command, then on Windows wait for the pipes its
	children still hold."""
	with subprocess.Popen(cmd, stdin=subprocess.DEVNULL if input is None else subprocess.PIPE, stdout=subprocess.PIPE,
			stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", env=env, start_new_session=not WINDOWS) as p:
		try:
			out, err = p.communicate(input, timeout=timeout)
		except BaseException:  # the timeout, and Ctrl-C, which does not reach the command's own session on POSIX
			kill_tree(p.pid)
			p.communicate()
			raise
	return subprocess.CompletedProcess(cmd, p.returncode, out, err)


def _run_for(cmd: list[str], seconds: float, env: dict[str, str] | None) -> subprocess.CompletedProcess:
	"""Run `cmd` for at most `seconds`, then kill it with all it started and raise subprocess.TimeoutExpired. Its output goes to
	a file: a pipe would stay open for as long as a helper of git's holds it (#88)."""
	with tempfile.TemporaryFile() as out:
		p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=out, stderr=out, env=env, start_new_session=not WINDOWS)
		try:
			p.wait(max(seconds, 0))
		except subprocess.TimeoutExpired:
			kill_tree(p.pid)
			p.wait()
			raise
		out.seek(0)
		return subprocess.CompletedProcess(cmd, p.returncode, out.read().decode("utf-8", "replace"), "")


def git(repo: str | Path, *args: str, check: bool = False, env: dict[str, str] | None = None, limit: float | None = None) -> subprocess.CompletedProcess:
	"""Run `git -C <repo> <args>` and capture its output as text. A failure raises GitError, with git's own message, only
	when `check` is set; otherwise the caller reads returncode. With `limit`, a git still running after that many seconds is
	killed, which raises GitTimeout in any case, and stdout holds what it wrote to stderr too."""
	cmd = ["git", "-C", str(repo), *args]
	if limit is None:
		r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, check=False)
	else:
		try:
			r = _run_for(cmd, limit, env)
		except subprocess.TimeoutExpired:
			raise GitTimeout(f"git {args[0]} did not finish in time in {repo}") from None
	if check and r.returncode != 0:
		raise GitError(f"git {args[0]} failed in {repo}: {(r.stderr or r.stdout).strip()}")
	return r


# How git says that the other side did not answer (in English: fetch_base sets LC_ALL): over https, over ssh or for a folder, git://.
NO_ANSWER = ("unable to access", "Could not read from remote repository", "unable to connect")


def fetch_within(timeout: float, repo: str | Path, *args: str) -> None:
	"""`git fetch -q --no-tags <args>`. Raises GitError with git's message, or GitTimeout after `timeout` seconds. No pipes: on
	Windows a timed-out run() waits for git-remote-https to let go of them, past the timeout (#88)."""
	with tempfile.TemporaryFile() as err:
		try:
			r = subprocess.run(["git", "-C", str(repo), "fetch", "-q", "--no-tags", *args], stdout=subprocess.DEVNULL, stderr=err,
				timeout=timeout, env={**os.environ, "GIT_TERMINAL_PROMPT": "0"}, check=False)
		except subprocess.TimeoutExpired:
			raise GitTimeout(f"git fetch took over {timeout} seconds in {repo}") from None
		if r.returncode != 0:
			err.seek(0)
			raise GitError(f"git fetch failed in {repo}: {err.read().decode('utf-8', 'replace').strip()}")


def fetch_base(repo: str | Path, base: str, timeout: float | None = None) -> str:
	"""Fetch the branch `base` from origin and return the commit this fetch brought back. The fetch writes it to a ref of its own:
	it need not write origin/<base>, and another fetch in the worktree rewrites FETCH_HEAD. Git refuses a fetch while another one
	moves the same ref: with four at once 18 of 24 failed, none with up to three more tries (#159). An address that does not
	answer gets one try. Raises GitError when the last try fails, and GitTimeout after `timeout` seconds in all."""
	deadline = None if timeout is None else time.monotonic() + timeout
	env = {**os.environ, "LC_ALL": "C"} | ({} if timeout is None else {"GIT_TERMINAL_PROMPT": "0"})
	own = f"refs/factory/fetched/{uuid.uuid4().hex}"
	ref = f"refs/heads/{base}:{own}"
	try:
		for pause in (0.2, 0.4, 0.8, None):
			try:
				git(repo, "fetch", "-q", "--no-tags", "origin", ref, check=True, env=env,
					limit=None if deadline is None else deadline - time.monotonic())
				break
			except GitError as e:
				if pause is None or any(said in str(e) for said in NO_ANSWER) or (deadline and time.monotonic() + pause >= deadline):
					raise
				time.sleep(pause)
		return git(repo, "rev-parse", "--verify", own, check=True).stdout.strip()
	finally:
		git(repo, "update-ref", "-d", own)


def read_base(repo: str | Path, base: str, path: str) -> tuple[str, bytes | None]:
	"""(the commit, the file's bytes there) for `path` on origin's `base` as just fetched and as stored, whatever objects are
	replaced here; None for a file the base does not have. Raises GitError when git cannot tell, so a caller never takes an
	error for a missing file."""
	commit = fetch_base(repo, base)
	return commit, read_files(repo, commit, path).get(path)


def read_files(repo: str | Path, commit: str, *paths: str) -> dict[str, bytes]:
	"""Each file at or under `paths` in `commit`, by its path, as stored. A path the commit does not have is left out. Raises
	GitError when git cannot tell: `cat-file` alone says "missing" both for a file that is not there and for one it cannot read."""
	listed = git(repo, "--no-replace-objects", "ls-tree", "-r", "-z", "--full-tree", commit, "--", *paths, check=True).stdout
	ids = {path: entry.split()[2] for entry, path in (line.split("\t", 1) for line in listed.split("\0") if line)}
	r = subprocess.run(["git", "-C", str(repo), "--no-replace-objects", "cat-file", "--batch"],
		input="".join(f"{id}\n" for id in ids.values()).encode(), capture_output=True, check=False)
	files, at = {}, 0
	for path, id in ids.items():
		end = r.stdout.find(b"\n", at)
		head = r.stdout[at:end].split()
		if r.returncode != 0 or end < 0 or len(head) != 3 or head[1] != b"blob":
			raise GitError(f"git cat-file could not read {path} of {commit[:12]} in {repo}: {r.stderr.decode('utf-8', 'replace').strip() or id}")
		at = end + 1 + int(head[2]) + 1
		files[path] = r.stdout[end + 1:at - 1]
	return files


def wait_for_exit_of_parent(pid: int) -> None:
	"""Return once `pid`, the process that started this one, is gone, also when it was killed."""
	if WINDOWS:
		import _winapi
		try:
			parent = _winapi.OpenProcess(_winapi.SYNCHRONIZE, False, pid)
		except OSError:  # already gone
			return
		_winapi.WaitForSingleObject(parent, _winapi.INFINITE)
	else:
		while os.getppid() == pid:
			threading.Event().wait(0.5)  # not time.sleep, which a test may have replaced


def retry_held(act: Callable[[], T]) -> T:
	"""`act` on a file. Windows refuses to replace, delete or read a file while another process (a virus scanner, an indexer)
	has it open: try again for up to 2 seconds. The longest refusal measured was 36 ms (#105)."""
	deadline = time.monotonic() + 2
	while True:
		try:
			return act()
		except PermissionError:
			if not WINDOWS or time.monotonic() >= deadline:
				raise
			time.sleep(0.01)


def delete(path: Path) -> None:
	"""Delete a file, also one held for a moment; a missing one is fine."""
	retry_held(lambda: path.unlink(missing_ok=True))


def write_atomic(path: Path, text: str | bytes) -> None:
	"""Write a whole file so a reader never sees half of it: a temporary file, then a rename over the old one."""
	tmp = path.with_name(f"{path.name}.tmp.{os.getpid()}")
	try:
		tmp.write_bytes(text if isinstance(text, bytes) else text.encode("utf-8"))
		retry_held(lambda: os.replace(tmp, path))
	except OSError:
		with contextlib.suppress(OSError):
			delete(tmp)
		raise


def append_line(path: Path, text: str) -> None:
	"""Append `text` to a log file under a lock on `<path>.lock`: on Windows an append is two steps (seek to the end, then
	write), so two writers at once can overwrite each other's line. If the lock stays busy for 5 seconds, write anyway."""
	with lock(path.with_name(path.name + ".lock"), wait=5):
		with open(path, "a", encoding="utf-8", newline="\n") as f:
			f.write(text)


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


def is_link(path: str | Path) -> bool:
	"""True for a symlink and, on Windows, for a junction (`os.path.islink` is False for a junction before Python 3.12)."""
	try:
		st = os.lstat(path)
	except OSError:
		return False
	if stat.S_ISLNK(st.st_mode):
		return True
	return bool(WINDOWS and st.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
		and st.st_reparse_tag == stat.IO_REPARSE_TAG_MOUNT_POINT)


def unlink_link(path: str | Path) -> None:
	"""Remove the link itself, never what it points at. A directory link goes with rmdir on Windows, unlink elsewhere."""
	try:
		os.unlink(path)
	except OSError:
		os.rmdir(path)


def drop_links(root: str | Path) -> list[str]:
	"""Remove every link (symlink or junction) anywhere under `root`, without ever following one; returns their paths.
	Run it before deleting a folder: a delete that follows a junction destroys the shared folder it points at, and one
	that stops at it leaves the junction (and so the folder) behind. Git for Windows does the second."""
	dropped, todo = [], [str(root)]
	while todo:
		here = todo.pop()
		try:
			entries = list(os.scandir(here))
		except OSError:
			continue
		for e in entries:
			if e.is_symlink() or (e.is_dir(follow_symlinks=False) and is_link(e.path)):
				unlink_link(e.path)
				dropped.append(e.path)
			elif e.is_dir(follow_symlinks=False):
				todo.append(e.path)
	return dropped


def remove_tree(path: str | Path) -> None:
	"""Delete a file, a link or a folder with everything in it, read-only files too. A link goes alone: what it points at stays."""
	if is_link(path):
		unlink_link(path)
	elif os.path.isdir(path):
		drop_links(path)

		def writable_then_retry(func, p, *_):
			os.chmod(p, stat.S_IWRITE)
			func(p)
		if sys.version_info >= (3, 12):
			shutil.rmtree(path, onexc=writable_then_retry)
		else:
			shutil.rmtree(path, onerror=writable_then_retry)
	elif os.path.lexists(path):
		os.unlink(path)
