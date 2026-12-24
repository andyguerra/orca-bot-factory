"""A Windows .exe that runs a given command with its own arguments added: how the tests put a fake in the place of a program.

It is the python.exe of a virtual environment, under another name. Python runs the environment's sitecustomize.py before
it reads its arguments as a script, and that file runs the command and exits with its code.
Also `python windows_exe.py <path>/Scripts/<name>.exe <command>...`, for the plugin's tests (plugin/fixture.ts).
"""
from __future__ import annotations

import shutil
import sys
import venv
from pathlib import Path


def make(exe: Path, command: list[str]) -> None:
	"""Make `exe`, which must be in a folder named Scripts: the environment is the folder above it."""
	root = exe.parent.parent
	venv.EnvBuilder().create(root)
	shutil.copyfile(exe.with_name("python.exe"), exe)
	(root / "Lib" / "site-packages" / "sitecustomize.py").write_text(
		f"import os, subprocess, sys\nos._exit(subprocess.call([*{command!r}, *sys.orig_argv[1:]]))\n", encoding="utf-8")


if __name__ == "__main__":
	make(Path(sys.argv[1]), sys.argv[2:])
