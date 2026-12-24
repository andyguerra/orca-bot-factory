"""A Windows .exe that runs a given command with its own arguments added: how the tests put a fake in the place of a program.

It is the python.exe of a virtual environment, under another name. Python runs the environment's sitecustomize.py before
it reads its arguments as a script, and that file runs the command and exits with its code. The first argument must not
be an option: Python would take it as its own. The plugin's tests (plugin/fixture.ts) run this file as a script.
"""
from __future__ import annotations

import shutil
import sys
import venv
from pathlib import Path


def make(root: Path, name: str, command: list[str]) -> Path:
	"""Make the environment in the folder `root` and return its `<name>.exe`, which runs `command`."""
	venv.EnvBuilder().create(root)
	exe = root / "Scripts" / f"{name}.exe"
	shutil.copyfile(exe.with_name("python.exe"), exe)
	(root / "Lib" / "site-packages" / "sitecustomize.py").write_text(
		f"import os, subprocess, sys\nos._exit(subprocess.call([*{command!r}, *sys.orig_argv[1:]]))\n", encoding="utf-8")
	return exe


if __name__ == "__main__":
	print(make(Path(sys.argv[1]), sys.argv[2], sys.argv[3:]))
