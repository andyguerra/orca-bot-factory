"""Install the one mypy the type check runs, with everything it needs at the versions and SHA-256s of mypy-requirements.txt,
in the state folder every workspace of this clone shares: python tools/dev/setup_mypy.py

Like setup_ruff.py, but pip picks the files: mypy is several packages, some compiled for one version of Python.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import setup_ruff

REQUIREMENTS = Path(__file__).resolve().with_name("mypy-requirements.txt")
# With this very interpreter: another one may be another version of Python, whose mypy this one can't find.
PYTHON = Path(sys.executable).as_posix()
SETUP = (f'"{PYTHON}"' if " " in PYTHON else PYTHON) + " tools/dev/setup_mypy.py"  # quoted, PowerShell needs `&` before it


def path(repo: Path) -> Path:
	"""Where the pinned mypy belongs. The path names the pinned set and the Python it is for, so after a change of either the
	older one isn't found."""
	pinned = hashlib.sha256(REQUIREMENTS.read_text(encoding="utf-8").encode()).hexdigest()[:12]
	return setup_ruff.path(repo).parents[1] / f"mypy-{pinned}-{sys.implementation.cache_tag}"


def install(repo: Path) -> Path:
	target = path(repo)
	if target.is_dir():
		return target
	part = target.with_name(f"{target.name}.{os.getpid()}.part")  # renamed when complete, so a half-made install isn't found
	try:
		r = subprocess.run([sys.executable, "-I", "-m", "pip", "install", "--isolated", "--disable-pip-version-check", "--quiet",
			"--no-deps", "--require-hashes", "--only-binary", ":all:", "--target", str(part), "-r", str(REQUIREMENTS)])
		if r.returncode != 0:
			sys.exit(f"pip could not install the pinned mypy (exit {r.returncode}): its message is above")
		os.rename(part, target)
	except OSError as e:
		if not target.is_dir():  # else another setup was first
			sys.exit(f"could not install {target}: {e}")
	finally:
		shutil.rmtree(part, ignore_errors=True)
	return target


if __name__ == "__main__":
	print(f"MYPY={install(Path(__file__).resolve().parents[2]).as_posix()}")
