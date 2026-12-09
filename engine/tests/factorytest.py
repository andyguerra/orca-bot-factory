"""Shared helpers for the factory's Python tests: a throwaway git repo holding a copy of the installed factory/."""
from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path

from factory import context
from factory.cli import FACTORY_DIR


class TempRepo:
	"""A temp git repo with factory/ copied in. Use as a context manager; the folder is removed afterwards."""

	def __init__(self, name: str = "repo"):
		self._tmp = tempfile.TemporaryDirectory()
		self.tmp = Path(self._tmp.name).resolve()
		self.root = self.tmp / name
		self.root.mkdir()
		subprocess.run(["git", "init", "-q", str(self.root)], check=True)
		shutil.copytree(FACTORY_DIR, self.root / "factory", ignore=shutil.ignore_patterns("__pycache__"))
		self.factory = self.root / "factory"

	def append_config(self, text: str) -> None:
		with open(self.factory / "config.sh", "a", encoding="utf-8", newline="\n") as f:
			f.write(text)

	def ctx(self) -> context.Context:
		return context.load(self.factory)

	def __enter__(self) -> "TempRepo":
		return self

	def __exit__(self, *exc) -> None:
		self._tmp.cleanup()
