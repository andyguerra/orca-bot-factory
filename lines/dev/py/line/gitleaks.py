"""setup-gitleaks: install the one gitleaks the gate runs, at a pinned version with a checked SHA-256, in the state folder.

The gate never runs a gitleaks from PATH: only the binary this command installed, at a path that names its version, so a
version bump makes the gate stop with "run factory setup-gitleaks" instead of running an older gitleaks (#78).
"""
from __future__ import annotations

import hashlib
import http.client
import io
import os
import platform
import sys
import tarfile
import urllib.request
import zipfile
from pathlib import Path

from factory import host
from factory.context import Context
from factory.errors import Die, Usage

# 8.22.0 or newer: 8.21 writes `--report-path -` to a file named "-" instead of stdout (#78). CI pins the same version in
# .github/workflows/verify.yml; bump both together, and replace gitleaks-<version>.toml next to gate.py with the new
# version's default settings. Hashes from the release's gitleaks_<version>_checksums.txt.
VERSION = "8.30.1"
SHA256 = {
	"darwin_arm64.tar.gz": "b40ab0ae55c505963e365f271a8d3846efbc170aa17f2607f13df610a9aeb6a5",
	"darwin_x64.tar.gz": "dfe101a4db2255fc85120ac7f3d25e4342c3c20cf749f2c20a18081af1952709",
	"linux_arm64.tar.gz": "e4a487ee7ccd7d3a7f7ec08657610aa3606637dab924210b3aee62570fb4b080",
	"linux_x64.tar.gz": "551f6fc83ea457d62a0d98237cbad105af8d557003051f41f3e7ca7b3f2470eb",
	"windows_arm64.zip": "b95f5e4f5c425cedca7ee203d9afd29597e692c4924a12ed42f970537c72cc0f",
	"windows_x64.zip": "d29144deff3a68aa93ced33dddf84b7fdc26070add4aa0f4513094c8332afc4e",
}
SETUP = "factory setup-gitleaks"
EXE = "gitleaks.exe" if host.WINDOWS else "gitleaks"


def path(ctx: Context) -> Path:
	return ctx.state_dir / "tools" / f"gitleaks-{VERSION}" / EXE


def find(ctx: Context) -> str | None:
	"""The pinned gitleaks, or None when this command has not installed it."""
	p = path(ctx)
	return str(p) if p.is_file() else None


def asset() -> str:
	"""This machine's release asset suffix, such as windows_x64.zip."""
	system = {"win32": "windows", "linux": "linux", "darwin": "darwin"}.get(sys.platform, sys.platform)
	machine = {"amd64": "x64", "x86_64": "x64", "arm64": "arm64", "aarch64": "arm64"}.get(platform.machine().lower(), platform.machine())
	name = f"{system}_{machine}.{'zip' if system == 'windows' else 'tar.gz'}"
	if name not in SHA256:
		raise Die(f"no pinned gitleaks for {system}/{machine}: add its asset and SHA-256 to SHA256 in line/gitleaks.py")
	return name


def _download(url: str) -> bytes:
	with urllib.request.urlopen(url, timeout=120) as r:
		return r.read()


def _binary(name: str, data: bytes) -> bytes:
	"""The gitleaks binary inside the archive; nothing else is extracted."""
	if name.endswith(".zip"):
		with zipfile.ZipFile(io.BytesIO(data)) as z:
			return z.read(EXE)
	with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as t:
		member = t.extractfile(EXE)
		if member is None:
			raise Die(f"gitleaks {VERSION}: {EXE} in the archive is not a file")
		return member.read()


def install(ctx: Context) -> Path:
	target = path(ctx)
	if target.is_file():
		return target
	name = asset()
	url = f"https://github.com/gitleaks/gitleaks/releases/download/v{VERSION}/gitleaks_{VERSION}_{name}"
	try:
		data = _download(url)
	except (OSError, http.client.HTTPException) as e:
		raise Die(f"could not download {url}: {e}") from e
	if hashlib.sha256(data).hexdigest() != SHA256[name]:
		raise Die(f"gitleaks {VERSION} {name}: the SHA-256 does not match the pinned one; nothing installed")
	try:
		binary = _binary(name, data)
	except (KeyError, tarfile.TarError, zipfile.BadZipFile) as e:
		raise Die(f"gitleaks {VERSION} {name}: {EXE} not found in the archive ({e})") from e
	part = target.with_name(f"{EXE}.{os.getpid()}.part")  # its own name, so two setups at once do not share it
	try:
		target.parent.mkdir(parents=True, exist_ok=True)
		part.write_bytes(binary)
		part.chmod(0o755)
		os.replace(part, target)
	except OSError as e:
		part.unlink(missing_ok=True)
		if target.is_file():  # Windows refuses the replace while a setup that finished first holds the file (#262)
			return target
		raise Die(f"could not install {target}: {e}") from e
	return target


def run(ctx: Context, args: list[str]) -> int:
	if args:
		raise Usage("setup-gitleaks")
	print(f"GITLEAKS={install(ctx).as_posix()}")
	return 0
