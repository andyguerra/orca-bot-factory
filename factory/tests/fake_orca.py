"""A stand-in for the `orca` command in tests that run the real launcher (`ORCA=<wrapper>`, see TempRepo.fake_orca_env).

It answers only `orca worktree create --repo path:<repo> --base-branch <ref> --name <name> ... --json`, the way Orca does:
a git worktree under <repo's folder>/orca/workspaces/<repo name>/<name>, and the JSON `{"ok": true, "result": {"worktree":
{"path": ...}}}`. Anything else answers `ok: false` and exits 1, so a test never reaches the owner's real Orca.
With FAKE_ORCA_CREATE_SLEEP=<seconds> set, a create first sleeps that long, as a hung Orca does.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path


def make_worktree(repo: str, base: str, name: str) -> Path:
	"""Where and how Orca makes a workspace: <workspaceDir>/<repo name>/<name>, on a new branch from `base`."""
	root = Path(repo)
	path = root.parent / "orca" / "workspaces" / root.name / name
	subprocess.run(["git", "-C", str(root), "worktree", "add", "-q", "-b", f"fake/{name}", str(path), base],
		check=True, capture_output=True)
	return path


def main(argv: list[str]) -> int:
	opts = dict(zip(argv[2::2], argv[3::2]))
	if argv[:2] != ["worktree", "create"] or not opts.get("--repo", "").startswith("path:"):
		print(json.dumps({"ok": False, "error": {"code": "unsupported", "message": f"fake orca: {' '.join(argv)}"}}))
		return 1
	time.sleep(float(os.environ.get("FAKE_ORCA_CREATE_SLEEP") or 0))
	path = make_worktree(opts["--repo"][len("path:"):], opts["--base-branch"], opts["--name"])
	print(json.dumps({"ok": True, "result": {"worktree": {"path": path.as_posix(), "comment": opts.get("--comment", "")}}}))
	return 0


if __name__ == "__main__":
	sys.exit(main(sys.argv[1:]))
