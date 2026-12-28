"""Reads factory/config.sh and factory/project.env the way bash sources them, without starting bash.

The files are lines of KEY=value. A value is "double quoted" (with $NAME, ${NAME} and ${NAME:-default} expanded),
'single quoted' (literal) or a bare word, optionally followed by a # comment. Anything else bash would run or expand ($(...), `...`, other ${...}
forms) is an error, not a different value. Like bash, a value set in the file wins
over the environment, and a key the file does not set comes from the environment.
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Mapping

_LINE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)=(.*)$")
_EXPAND = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}|\$([A-Za-z_][A-Za-z0-9_]*)")


class ConfigError(ValueError):
	pass


def parse(text: str, env: Mapping[str, str]) -> dict[str, str]:
	values: dict[str, str] = {}

	def lookup(name: str) -> str:
		return values[name] if name in values else env.get(name, "")

	def expand(s: str) -> str:
		def one(m: re.Match) -> str:
			name = m.group(1) or m.group(3)
			got = lookup(name)
			return got if got or m.group(2) is None else expand(m.group(2))
		return _EXPAND.sub(one, s)

	def shell_only(s: str) -> bool:
		"""Syntax bash would run or expand that this reader does not: $(...), $((...)), `...`, other ${...} forms."""
		rest = _EXPAND.sub("", s)
		return "$(" in rest or "${" in rest or "`" in rest

	for n, raw in enumerate(text.splitlines(), 1):
		line = raw.strip()
		if not line or line.startswith("#"):
			continue
		m = _LINE.match(line)
		if not m:
			raise ConfigError(f"line {n}: not KEY=value: {raw}")
		key, rest = m.group(1), m.group(2)
		if rest.startswith('"'):
			end = rest.find('"', 1)
			if end < 0:
				raise ConfigError(f"line {n}: no closing double quote")
			if shell_only(rest[1:end]):
				raise ConfigError(f"line {n}: command or expansion this reader cannot run: {raw}")
			value, tail = expand(rest[1:end]), rest[end + 1:]
		elif rest.startswith("'"):
			end = rest.find("'", 1)
			if end < 0:
				raise ConfigError(f"line {n}: no closing single quote")
			value, tail = rest[1:end], rest[end + 1:]
		else:
			word = re.split(r"[\s#]", rest, maxsplit=1)[0]
			if shell_only(word):
				raise ConfigError(f"line {n}: command or expansion this reader cannot run: {raw}")
			value, tail = expand(word), rest[len(word):]
		if tail.strip() and not tail.strip().startswith("#"):
			raise ConfigError(f"line {n}: unexpected text after the value: {raw}")
		values[key] = value
	return values


class Config:
	"""The factory's settings: config.sh, then project.env, over the environment."""

	def __init__(self, values: Mapping[str, str], env: Mapping[str, str]):
		self._values = dict(values)
		self._env = env

	@classmethod
	def load(cls, factory_dir: Path, env: Mapping[str, str] | None = None) -> "Config":
		env = os.environ if env is None else env
		values: dict[str, str] = {}
		for name in ("config.sh", "project.env"):
			p = factory_dir / name
			if p.is_file():
				values.update(parse(p.read_text(encoding="utf-8"), {**env, **values}))
		return cls(values, env)

	def get(self, key: str, default: str = "") -> str:
		if key in self._values:
			return self._values[key]
		return self._env.get(key, default)

	def int(self, key: str, default: int) -> int:
		v = self.get(key)
		return int(v) if v.strip() else default
