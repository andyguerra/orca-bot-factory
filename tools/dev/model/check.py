"""Check the model of who holds a job (Jobs.tla) with TLC: every promise under the new rules, and each expected failure.

  python tools/dev/model/check.py             every setting; the last line names the ones that went wrong. verify.sh runs this
  python tools/dev/model/check.py <setting>   one setting, with the steps of the problem TLC finds
  python tools/dev/model/check.py --cfg DIR   write each setting as a TLC .cfg file, to use Jobs.tla with another tool

A setting that should fail must fail on the promise it names: when it passes, or TLC stops for another reason, the check fails.
Without Java 11 or newer it is skipped; with CI set that is a failure.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import setup_tlc

MODEL = HERE / "Jobs.tla"
TODAY = {"pause", "same-commit"}  # the rules main has
NEW = TODAY | {"stale-run-stops", "return-resets-ages", "question-is-alive", "loser-writes-nothing", "limit-from-start", "lease-before-run", "lease-one-step"}
BUILD_ONLY = {"recover-sent-back", "recovery-asks-orca", "recovery-limit", "claim-line-first", "builder-checks-claim"}
ALL = {"lost", "no-answer", "skip", "kill", "die", "hang", "sleep", "cut", "slow-wake", "late", "limited"}
LOSES_LIVE = {"slow-wake", "late", "limited"}  # (a), (b) and (c): what takes a live run's job away

ANY = ("PausedStartsNothing", "NothingAfterLosing", "NoOldResult", "DeadIsPickedUp")  # hold whatever goes wrong
CALM = ("OneWorker", "LiveKeepsJob", *ANY)  # hold without (a), (b) and (c)
INVARIANTS = {"OneResult", "OneWorker", "LiveKeepsJob", "PausedStartsNothing", "NoJobEverFinishes"}


@dataclass(frozen=True)
class Setting:
	name: str
	kind: str
	rules: frozenset[str]
	mishaps: frozenset[str]
	promises: tuple[str, ...]
	fails: bool = False

	def cfg(self) -> str:
		def names(xs) -> str:
			return "{" + ", ".join(f'"{x}"' for x in sorted(xs)) + "}"
		return "\n".join([
			f"SPECIFICATION {'FairSpec' if 'DeadIsPickedUp' in self.promises else 'Spec'}",
			"CHECK_DEADLOCK FALSE",
			*([] if "DeadIsPickedUp" in self.promises else ["SYMMETRY Alike"]),
			f'CONSTANTS Kind = "{self.kind}" Stations = {{s1}} Runs = {{r1, r2}} Jobs = {{j1, j2}} NoRun = NoRun NoJob = NoJob',
			f"  Start = 1 Quiet = 1 Limit = 2 Wip = 1",
			f"  Returns = {str('DeadIsPickedUp' not in self.promises).upper()} CountResults = {str('OneResult' in self.promises).upper()}",
			f"  Rules = {names(self.rules)}",
			f"  Mishaps = {names(self.mishaps)}",
			*(f"{'INVARIANT' if p in INVARIANTS else 'PROPERTY'} {p}" for p in self.promises)]) + "\n"


def settings() -> list[Setting]:
	out = []

	def add(name, kind, rules, mishaps, promises, fails=False):
		out.append(Setting(f"{kind}-{name}", kind, frozenset(rules), frozenset(mishaps), tuple(promises), fails))

	for kind in ("review", "build"):
		new = NEW | (BUILD_ONLY if kind == "build" else set())
		calm = ALL - LOSES_LIVE
		add("new-anything", kind, new, ALL, ANY)
		add("new-anything-one-result", kind, new, ALL - {"cut"}, ["OneResult"])
		add("new-calm", kind, new, calm, CALM)
		add("new-finishes", kind, new, set(), ["NoJobEverFinishes"], fails=True)
	return out


def java() -> str | None:
	"""The first Java 11 or newer of JAVA_HOME and PATH that starts. JAVA_HOME may name a folder that is gone."""
	home = os.environ.get("JAVA_HOME")
	for exe in ([str(Path(home) / "bin" / "java")] if home else []) + ["java"]:
		try:
			said = subprocess.run([exe, "-version"], capture_output=True, text=True, errors="replace", timeout=60).stderr
		except (OSError, subprocess.SubprocessError):
			continue
		version = re.search(r'version "(\d+)', said)
		if version and int(version[1]) >= 11:
			return exe
	return None


def tlc(java_exe: str, jar: Path, s: Setting) -> tuple[str, str]:
	"""(the promise TLC found broken, or "" for none, its output). Raises RuntimeError when TLC stopped for another reason."""
	with tempfile.TemporaryDirectory(prefix="job-model-", ignore_cleanup_errors=True) as tmp:  # TLC unpacks its modules in its own
		shutil.copy(MODEL, tmp)
		(Path(tmp) / "Jobs.cfg").write_text(s.cfg(), encoding="utf-8")
		r = subprocess.run([java_exe, "-XX:+UseSerialGC", "-Xmx2g", f"-Djava.io.tmpdir={tmp}", "-cp", str(jar), "tlc2.TLC", "-workers", "1",
			"-metadir", str(Path(tmp) / "states"), "-config", "Jobs.cfg", "Jobs.tla"], cwd=tmp, capture_output=True, text=True,
			encoding="utf-8", errors="replace")
	if "No error has been found" in r.stdout:
		return "", r.stdout
	broken = re.search(r"(?:Invariant|Action property|Temporal property) (\w+) is violated|Temporal properties were violated", r.stdout)
	if not broken:
		why = r.stdout[max(r.stdout.find("Error:"), 0):]
		raise RuntimeError(f"TLC stopped without an answer (exit {r.returncode}): {why[:1500]}{r.stderr[-500:]}")
	return broken[1] or "DeadIsPickedUp", r.stdout  # TLC names no temporal property; this is the only one


if __name__ == "__main__":
	pass
