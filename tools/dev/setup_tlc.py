"""Install the one TLC the model of the locks runs (tools/dev/model/), at a pinned version with a checked SHA-256, in the
state folder every workspace of this clone shares: python tools/dev/setup_tlc.py

A tool of this repo only: an installed factory doesn't need it, so it isn't a `factory` command.
"""
from __future__ import annotations

import hashlib
import http.client
import os
import subprocess
import sys
import urllib.request
from pathlib import Path

# To bump: the release publishes no hash for 1.7.4, so this one was computed from the download (#251).
VERSION = "1.7.4"
SHA256 = "936a262061c914694dfd669a543be24573c45d5aa0ff20a8b96b23d01e050e88"
URL = f"https://github.com/tlaplus/tlaplus/releases/download/v{VERSION}/tla2tools.jar"
SETUP = "python tools/dev/setup_tlc.py"


def path(repo: Path) -> Path:
	"""Where the pinned jar belongs. The path names the version, so after a bump the older one isn't found."""
	common = subprocess.run(["git", "-C", str(repo), "rev-parse", "--path-format=absolute", "--git-common-dir"],
		capture_output=True, text=True, encoding="utf-8", check=True).stdout.strip()
	return Path(common) / "factory" / "tools" / f"tlc-{VERSION}" / "tla2tools.jar"


def download(url: str) -> bytes:
	with urllib.request.urlopen(url, timeout=120) as r:
		return r.read()


def install(repo: Path) -> Path:
	target = path(repo)
	if target.is_file():
		return target
	try:
		data = download(URL)
	except (OSError, http.client.HTTPException) as e:
		sys.exit(f"could not download {URL}: {e}")
	if hashlib.sha256(data).hexdigest() != SHA256:
		sys.exit(f"TLC {VERSION}: the SHA-256 does not match the pinned one; nothing installed")
	target.parent.mkdir(parents=True, exist_ok=True)
	part = target.with_name(f"{target.name}.{os.getpid()}.part")  # its own name, so two setups at once do not share it
	part.write_bytes(data)
	os.replace(part, target)
	return target


if __name__ == "__main__":
	print(f"TLC={install(Path(__file__).resolve().parents[2]).as_posix()}")
