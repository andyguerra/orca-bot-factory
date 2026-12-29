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
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import setup_tlc

MODEL = HERE / "Jobs.tla"
SHARED = {"pause", "stale-run-stops", "return-resets-ages", "question-is-alive", "limit-from-start", "lease-before-run", "lease-one-step"}
# The rules to build towards. Which of them main has is written only at the top of Jobs.tla: no setting depends on it.
RULES = {"review": SHARED | {"same-commit", "loser-writes-nothing", "join-skips-picked"},
	"build": SHARED | {"recover-sent-back", "recovery-asks-orca", "recovery-limit", "claim-line-first", "builder-checks-claim"}}
LOSES_LIVE = {"slow-wake", "late", "limited"}  # (a), (b) and (c): what takes a live run's job away
CALM = {"lost", "no-answer", "skip", "kill", "die", "hang", "sleep", "cut"}
ALL = CALM | LOSES_LIVE

INVARIANTS = {"OneResult", "OneWorker", "LiveKeepsJob", "PausedStartsNothing", "NoJobEverFinishes"}


@dataclass(frozen=True)
class Setting:
	name: str
	kind: str
	rules: frozenset[str]
	mishaps: frozenset[str]
	promises: tuple[str, ...]
	fails: bool = False
	step: str = ""  # a failure must go through this step of Jobs.tla
	one_round: bool = False  # one job new, the other sent back; else both start new and may come back

	def cfg(self) -> str:
		def names(xs) -> str:
			return "{" + ", ".join(f'"{x}"' for x in sorted(xs)) + "}"
		return "\n".join([
			f"SPECIFICATION {'FairSpec' if 'DeadIsPickedUp' in self.promises else 'Spec'}",
			"CHECK_DEADLOCK FALSE",
			*([] if "DeadIsPickedUp" in self.promises else ["SYMMETRY Alike"]),
			f'CONSTANTS Kind = "{self.kind}" Stations = {{s1}} Runs = {{r1, r2}} Jobs = {{j1, j2}} NoRun = NoRun NoJob = NoJob',
			"  Start = 1 Quiet = 1 Limit = 2 Wip = 1",
			f"  Returns = {str(not self.one_round).upper()} CountResults = {str('OneResult' in self.promises).upper()}",
			f"  Rules = {names(self.rules)}",
			f"  Mishaps = {names(self.mishaps)}",
			*(f"{'INVARIANT' if p in INVARIANTS else 'PROPERTY'} {p}" for p in self.promises)]) + "\n"


# The known problems: the issue, the new rules that hide the others, what goes wrong, and the step the problem turns on. They
# start from the rules main had when the model was written, so they show also after their fixes are on main.
BEFORE_FIXES = {"review": {"pause", "same-commit"}, "build": {"pause"}}
KNOWN = (("167", set(), {"lost"}, "AnswerIsLost"),
	("228", {"stale-run-stops"}, {"sleep"}, "PcSleeps"),
	("151", {"stale-run-stops", "return-resets-ages", "lease-one-step"}, set(), "RunAsks"))

# The new rules without one: the promise that breaks. From CALM, or from ALL where only a run that lost its job breaks it.
WITHOUT = {
	"review": {"stale-run-stops": "OneWorker", "return-resets-ages": "OneWorker", "question-is-alive": "OneWorker", "limit-from-start": "OneWorker",
		"lease-one-step": "OneWorker", "lease-before-run": "DeadIsPickedUp", "pause": "PausedStartsNothing",
		"loser-writes-nothing": "NothingAfterLosing", "same-commit": "NoOldResult"},
	"build": {"return-resets-ages": "OneWorker", "question-is-alive": "OneWorker", "lease-before-run": "DeadIsPickedUp",
		"recover-sent-back": "DeadIsPickedUp", "recovery-limit": "DeadIsPickedUp", "claim-line-first": "DeadIsPickedUp",
		"pause": "PausedStartsNothing", "builder-checks-claim": "NothingAfterLosing"},
}
FROM_ALL = {"loser-writes-nothing", "same-commit", "builder-checks-claim"}


def settings() -> list[Setting]:
	out = []

	def add(name: str, kind: str, rules: set[str], mishaps: set[str], *promises: str, **more) -> None:
		out.append(Setting(f"{kind}-{name}", kind, frozenset(rules), frozenset(mishaps), promises, **more))

	for kind in ("review", "build"):
		new = RULES[kind]
		add("new-anything", kind, new, ALL, "PausedStartsNothing", "NothingAfterLosing", "NoOldResult")
		add("new-anything-dead", kind, new, LOSES_LIVE | {"die", "hang", "no-answer"}, "DeadIsPickedUp", one_round=True)
		add("new-anything-result", kind, new, ALL - {"cut"}, "OneResult")
		add("new-calm", kind, new, CALM, "OneWorker", "LiveKeepsJob", "DeadIsPickedUp", "PausedStartsNothing", "NothingAfterLosing", "NoOldResult")
		add("cut-result", kind, new, CALM, "OneResult", fails=True)
		add("finishes", kind, new, set(), "NoJobEverFinishes", fails=True)  # or a model that never gets that far would pass
		for issue, more, mishaps, step in KNOWN:
			add(f"known-{issue}", kind, BEFORE_FIXES[kind] | more, mishaps, "OneWorker", fails=True, step=step)
		for rule, promise in WITHOUT[kind].items():
			if promise == "DeadIsPickedUp":  # slow to check: fewer mishaps are enough to break it
				add(f"without-{rule}", kind, new - {rule}, {"die", "hang"}, promise, fails=True, one_round=True)
			else:
				add(f"without-{rule}", kind, new - {rule}, ALL if rule in FROM_ALL else CALM, promise, fails=True)

	# A review's job may be sent to be joined (#366). The note that a run picked it protects it without the other fixes too, but
	# only up to the time limit.
	new, before = RULES["review"], BEFORE_FIXES["review"] | {"return-resets-ages"}
	add("new-join", "review", new, ALL - {"late"}, "NoJobMovedUnderReview")
	add("without-join-skips-picked", "review", new - {"join-skips-picked"}, ALL - {"late"}, "NoJobMovedUnderReview", fails=True)
	add("new-join-late", "review", new, {"late"}, "NoJobMovedUnderReview", fails=True, step="SendsToJoin")
	add("before-join", "review", before | {"join-skips-picked"}, ALL - {"late"}, "NoJobMovedUnderReview")
	add("before-join-unprotected", "review", before, set(), "NoJobMovedUnderReview", fails=True, step="SendsToJoin")

	# A build station's claim outlives its lease, so with recovery asking Orca it is safe from (c) too, and it needs these
	# rules only where recovery does not ask.
	new = RULES["build"]
	add("new-limited", "build", new, CALM | {"limited"}, "OneWorker", "LiveKeepsJob")
	add("without-recovery-asks-orca", "build", new - {"recovery-asks-orca"}, CALM | {"limited"}, "OneWorker", fails=True)
	for rule in ("stale-run-stops", "limit-from-start", "lease-one-step"):
		add(f"without-recovery-asks-orca-and-{rule}", "build", new - {"recovery-asks-orca", rule}, CALM, "OneWorker", fails=True)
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


def tlc(java_exe: str, jar: Path, s: Setting) -> str:
	"""What TLC says about the setting. Each TLC gets a folder of its own: it unpacks its standard modules there."""
	with tempfile.TemporaryDirectory(prefix="job-model-", ignore_cleanup_errors=True) as tmp:
		shutil.copy(MODEL, tmp)
		(Path(tmp) / "Jobs.cfg").write_text(s.cfg(), encoding="utf-8")
		r = subprocess.run([java_exe, "-XX:+UseSerialGC", "-Xmx2g", f"-Djava.io.tmpdir={tmp}", "-cp", str(jar), "tlc2.TLC", "-workers", "1",
			"-lncheck", "final", "-difftrace", "-metadir", str(Path(tmp) / "states"), "-config", "Jobs.cfg", "Jobs.tla"],
			cwd=tmp, capture_output=True, text=True, encoding="utf-8", errors="replace")
	return r.stdout + r.stderr


def broken(said: str) -> str | None:
	"""The promise TLC found broken, "" when all hold, None when it stopped for another reason."""
	if "Model checking completed. No error has been found." in said:
		return ""
	if "Temporal properties were violated." in said:  # TLC does not name it; DeadIsPickedUp is the only one
		return "DeadIsPickedUp"
	found = re.search(r"(?:Invariant|Action property) (\w+) is violated", said)
	return found[1] if found else None


def wrong(s: Setting, said: str) -> str:
	"""Why TLC's answer is not the one the setting expects, or ""."""
	got = broken(said)
	if got is None:
		return "TLC stopped without an answer"
	if not s.fails:
		return f"{got} is broken" if got else ""
	if got != s.promises[0]:
		return f"{s.promises[0]} should be broken, but " + (f"{got} is" if got else "everything holds")
	return "" if not s.step or f"<{s.step}" in said else f"{got} is broken, but not through {s.step}"


def check(chosen: list[Setting], java_exe: str, jar: Path, show: bool) -> int:
	start, bad = time.monotonic(), []
	with ThreadPoolExecutor(2) as pool:  # two at most: other gates run on this PC at the same time
		for s, said in zip(chosen, pool.map(lambda s: tlc(java_exe, jar, s), chosen)):
			why = wrong(s, said)
			if why:
				bad.append(s.name)
			print(f"FAIL {s.name}: {why}" if why else f"ok   {s.name}: " + (f"{s.promises[0]} breaks, as it should" if s.fails else "all hold"))
			if why or show:
				print(said)
	if bad:
		print(f"FAIL job model: {len(bad)} of {len(chosen)} settings went wrong: {' '.join(bad)}")
		return 1
	print(f"ok   job model ({len(chosen)} settings, {time.monotonic() - start:.0f} s)")
	return 0


def main(args: list[str]) -> int:
	every = settings()
	if args[:1] == ["--cfg"] and len(args) == 2:
		for s in every:
			(Path(args[1]) / f"{s.name}.cfg").write_text(s.cfg(), encoding="utf-8")
		return 0
	chosen = [s for s in every if s.name in args] if args else every
	if len(chosen) != len(args or every):
		print("no such setting; there are:", *(s.name for s in every), sep="\n  ")
		return 2
	java_exe = java()
	if not java_exe:
		ci = bool(os.environ.get("CI"))
		print(f"{'FAIL' if ci else 'skip'} job model: no Java 11 or newer")
		return int(ci)
	jar = setup_tlc.path(HERE)
	if not jar.is_file():
		print(f"FAIL job model: TLC {setup_tlc.VERSION} is not installed: run `{setup_tlc.SETUP}`")
		return 1
	return check(chosen, java_exe, jar, show=bool(args))


if __name__ == "__main__":
	sys.stdout.reconfigure(encoding="utf-8")
	sys.exit(main(sys.argv[1:]))
