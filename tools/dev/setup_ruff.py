"""Install the one Ruff the design checks run, at a pinned version with a checked SHA-256, in the state folder every
workspace of this clone shares: python tools/dev/setup_ruff.py

Like `factory setup-gitleaks`, but a tool of this repo only: an installed factory doesn't need Ruff, so it isn't a
`factory` command.
"""
from __future__ import annotations

import hashlib
import http.client
import io
import os
import platform
import subprocess
import sys
import tarfile
import urllib.request
import zipfile
from pathlib import Path

# To bump: the hashes are each asset's `digest` in https://api.github.com/repos/astral-sh/ruff/releases/tags/<version>.
VERSION = "0.17.8"
SHA256 = {
	"ruff-aarch64-apple-darwin.tar.gz": "4a03725c823daa642e533db3a50b8d76b11149626ec39b0bcc1ad4b356704f5b",
	"ruff-aarch64-pc-windows-msvc.zip": "fddc23e264ebc264a3cb9bd756de5790aebf207537a21c29b135e8895dedf6b3",
	"ruff-aarch64-unknown-linux-musl.tar.gz": "4c2f3c40d424e66fb888fad9b4fdae1f08459f45ddd09bb5b517cbdeac41e2aa",
	"ruff-x86_64-apple-darwin.tar.gz": "5e195932481573e33ff329a081bf115d0f6aa551d81375810e6a23dcdedf6fb4",
	"ruff-x86_64-pc-windows-msvc.zip": "ed862f3aa59beac013c20006dc283b2b8db9ffe2eae04d2fbe36e2ada9c2bed0",
	"ruff-x86_64-unknown-linux-musl.tar.gz": "fdd7fac9ac7658db5c045c6683438e08e3f524f9bad68ed7e898b96e3915b96e",
}
SETUP = "python tools/dev/setup_ruff.py"
EXE = "ruff.exe" if sys.platform == "win32" else "ruff"


def path(repo: Path) -> Path:
	"""Where the pinned Ruff belongs. The path names the version, so after a bump the older one isn't found."""
	common = subprocess.run(["git", "-C", str(repo), "rev-parse", "--path-format=absolute", "--git-common-dir"],
		capture_output=True, text=True, encoding="utf-8", check=True).stdout.strip()
	return Path(common) / "factory" / "tools" / f"ruff-{VERSION}" / EXE


def asset() -> str:
	machine = {"amd64": "x86_64", "arm64": "aarch64"}.get(platform.machine().lower(), platform.machine().lower())
	system = {"win32": "pc-windows-msvc.zip", "darwin": "apple-darwin.tar.gz"}.get(sys.platform, "unknown-linux-musl.tar.gz")
	return f"ruff-{machine}-{system}"


def download(url: str) -> bytes:
	with urllib.request.urlopen(url, timeout=120) as r:
		return r.read()


def binary(name: str, data: bytes) -> bytes:
	if name.endswith(".zip"):
		with zipfile.ZipFile(io.BytesIO(data)) as z:
			return z.read(EXE)
	with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as t:
		return t.extractfile(f"{name.removesuffix('.tar.gz')}/{EXE}").read()


def install(repo: Path) -> Path:
	target = path(repo)
	if target.is_file():
		return target
	name = asset()
	if name not in SHA256:
		sys.exit(f"no pinned Ruff for this machine: add {name} and its SHA-256 to SHA256 in tools/dev/setup_ruff.py")
	url = f"https://github.com/astral-sh/ruff/releases/download/{VERSION}/{name}"
	try:
		data = download(url)
	except (OSError, http.client.HTTPException) as e:
		sys.exit(f"could not download {url}: {e}")
	if hashlib.sha256(data).hexdigest() != SHA256[name]:
		sys.exit(f"{name} {VERSION}: the SHA-256 does not match the pinned one; nothing installed")
	try:
		program = binary(name, data)
	except KeyError:
		sys.exit(f"{name} {VERSION}: no {EXE} in it; nothing installed")
	part = target.with_name(f"{EXE}.{os.getpid()}.part")  # its own name, so two setups at once do not share it
	try:
		target.parent.mkdir(parents=True, exist_ok=True)
		part.write_bytes(program)
		part.chmod(0o755)
		os.replace(part, target)
	except OSError as e:
		part.unlink(missing_ok=True)
		sys.exit(f"could not install {target}: {e}")
	return target


if __name__ == "__main__":
	print(f"RUFF={install(Path(__file__).resolve().parents[2]).as_posix()}")
