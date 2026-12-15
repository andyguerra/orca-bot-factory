"""Attaches this project's stations to the Orca Bots team (bots are shared by every project; see PLAYBOOK §The bot team).

Stations, schedules, models and prechecks live in factory/stations.tsv. Safe to rerun. Two modes (FACTORY_SCHEDULER, config.sh):
  nhip (default): one automation "<project> · Nhịp" on Laurie whose precheck `factory tick` dispatches each station run (#118);
                  removes old station automations named in the table.
  stations (the way back, `FACTORY_SCHEDULER=stations factory setup-bots`): disables and removes Nhịp, removes one-off runs not
                  yet run, clears leases, then recreates one automation per station (with model fallbacks through `factory lane`).
"""
from __future__ import annotations

import json
import re
import shlex
from pathlib import Path
from typing import Callable

from . import guard, host, stations
from .context import Context
from .orca import Orca, find_id, walk

_PENDING_RUN = re.compile(r" · [0-9]{2}/[0-9]{2} [0-9]{2}:[0-9]{2}$")  # the name of a one-off run made by the tick


NHIP_BOT = "Laurie"  # the bot the Nhịp automation runs on


class SetupError(Exception):
	pass


def precheck_command(bin_dir: str, windows: bool = host.WINDOWS) -> str:
	"""The one precheck of the Nhịp automation, as the shell Orca runs it reads it (cmd.exe on Windows, sh elsewhere).
	Exit code 1 of `factory tick` stays 1, so Nhịp spends no model run. Anything else becomes 0, so the alarm run tells the
	owner: an alarm tick (0), a crash, a missing launcher. A plain `call` of a missing file gives code 1 in cmd.exe, so the
	Windows line tests for the file first."""
	if windows:
		b = bin_dir.replace("/", "\\")
		return (f'if not exist "{b}\\factory.cmd" (exit /b 0) else (call "{b}\\factory.cmd" tick & '
			"if errorlevel 2 (exit /b 0) else if errorlevel 1 (exit /b 1) else (exit /b 0))")
	return f'"{bin_dir}/factory" tick; [ $? -eq 1 ] && exit 1; exit 0'


def alarm_prompt(project: str, main: str, state: str, launcher: str, language: str) -> str:
	"""What the Nhịp run does when its precheck exits 0. It names no shell syntax, so Codex's PowerShell and Git bash both work."""
	return (f"Nhịp alarm run ({project}). Read the last 20 lines of {state}/nhip/error.log if it exists "
		f"(PowerShell: Get-Content -Tail 20; elsewhere: tail -n 20); if not, report \"the Nhịp precheck could not run\", "
		f"with the output of `git -C {main} branch --show-current` and the path to {launcher}. "
		f"Send the owner 3 lines in {language or 'English'}: what happened, since when, what to do. Change nothing.")


def _suffix(label: str) -> str:
	return {"codex": " (GPT fallback)", "opus": " (Opus fallback)"}.get(label, f" ({label} fallback)")


def _script(path: str, *args: str) -> str:
	"""A command line that runs a shell script from a precheck: Windows needs Git's bash in front of it."""
	if host.WINDOWS:
		return " ".join([f'"{host.find_bash()}"', f'"{path.replace(chr(92), "/")}"', *args])
	return " ".join([shlex.quote(path), *args])


def scheduler(cfg) -> str:
	"""FACTORY_SCHEDULER: nhip (the default) or stations."""
	mode = cfg.get("FACTORY_SCHEDULER") or "nhip"
	if mode not in ("nhip", "stations"):
		raise SetupError("FACTORY_SCHEDULER must be nhip or stations")
	return mode


def nhip_name(project: str) -> str:
	return f"{project} · Nhịp"


def station_names(project: str, st: stations.Station) -> list[str]:
	"""The automations of one station in `stations` mode: one per model of its chain."""
	return [f"{project} · {st.name}{'' if i == 0 else _suffix(link.label)}" for i, link in enumerate(st.chain)]


def owned_names(mode: str, project: str, table: list[stations.Station]) -> list[str]:
	"""The automations setup-bots keeps in place in this scheduler mode (the ones `factory status` reports)."""
	return [nhip_name(project)] if mode == "nhip" else [n for st in table for n in station_names(project, st)]


GUARD = '/factory" guard; '  # what marks a PreToolUse hook command as the factory's guard


def guard_command(bin_dir: str) -> str:
	"""The workspace guard's PreToolUse hook command (#86). Claude Code runs a hook command in Git's bash on Windows too
	(pstack's SessionStart hook is a .sh file), so the sh launcher serves every system. Only the guard's own refusal
	becomes the blocking exit code 2; a missing launcher or a crash allows the call (guard.py)."""
	return f'"{bin_dir}{GUARD}[ $? -eq {guard.REFUSED} ] && exit 2; exit 0'


def _is_guard(group) -> bool:
	"""A PreToolUse group of the factory's guard, from this install or another path."""
	return isinstance(group, dict) and any(isinstance(h, dict) and GUARD in str(h.get("command", ""))
		for h in group.get("hooks") or [])


def _with_guard(groups: list, command: str) -> list:
	"""The PreToolUse groups with the guard running `command` on Bash and PowerShell calls: an earlier guard group is
	replaced where it stands, every other group kept."""
	ours = {"matcher": "Bash|PowerShell", "hooks": [{"type": "command", "command": command}]}
	if not any(_is_guard(g) for g in groups):
		return [*groups, ours]
	return [ours if _is_guard(g) else g for g in groups]


def bot_settings(bots: Path, names: set[str], guard: str, say: Callable[[str], None]) -> None:
	"""In the .claude/settings.json of each named bot's home, keeping its other keys: set PSTACK_SESSION_HOOK=off (#47) and
	install the workspace guard hook (#86). Orca starts a local bot's session in its home (stablyai/orca
	src/main/runtime/session-tabs/chat/structured-session-create-support.ts, `hostLaunchDirectory`), so Claude Code reads
	that file there, and pstack's hooks/session-start.sh exits on the variable; the owner's own sessions keep the hook. Orca
	writes only .claude/skills in a home (src/main/bots/bot-skill-projects.ts, from a source search, not yet seen live), so
	the file should stay as written. A home is
	found by the name in its bot.json (the folder name may differ); a bot with no home on this computer is skipped."""
	for card in sorted(bots.glob("*/bot.json")):
		try:
			name = json.loads(card.read_text(encoding="utf-8")).get("name")
		except (OSError, ValueError, AttributeError):
			continue
		if name not in names:
			continue
		path = card.parent / ".claude" / "settings.json"
		try:
			settings = json.loads(path.read_text(encoding="utf-8-sig")) if path.is_file() else {}
		except (OSError, ValueError) as e:
			raise SetupError(f"cannot read {path} ({e}): fix it, then rerun setup-bots") from e
		env = settings.get("env", {}) if isinstance(settings, dict) else None
		hooks = settings.get("hooks", {}) if isinstance(settings, dict) else None
		if not isinstance(env, dict) or not isinstance(hooks, dict) or not isinstance(hooks.get("PreToolUse", []), list):
			raise SetupError(f"{path}: expected a JSON object with \"env\" and \"hooks\" objects; fix it, then rerun setup-bots")
		changes = []
		if env.get("PSTACK_SESSION_HOOK") != "off":
			settings["env"] = {**env, "PSTACK_SESSION_HOOK": "off"}
			changes.append("pstack hook off")
		groups = hooks.get("PreToolUse", [])
		if _with_guard(groups, guard) != groups:
			settings["hooks"] = {**hooks, "PreToolUse": _with_guard(groups, guard)}
			changes.append("workspace guard on")
		if not changes:
			continue
		try:
			path.parent.mkdir(exist_ok=True)
			path.write_text(json.dumps(settings, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
		except OSError as e:
			raise SetupError(f"cannot write {path} ({e.strerror}): fix it, then rerun setup-bots") from e
		for change in changes:
			say(f"{change} for {name}")


def run(ctx: Context, orca: Orca, seed: Callable[[], None], say: Callable[[str], None] = print,
		slot: Path | None = None, bots: Path | None = None) -> None:
	"""Set up the Nhịp automation, or the older one-automation-per-station schedule. `seed` is Tick.seed. Either way,
	turn pstack's session hook off and the workspace guard on for the station table's bots (homes under `bots`, default
	~/.orca/bots)."""
	cfg = ctx.cfg
	mode = scheduler(cfg)
	M = stations.native_main(cfg.get("FACTORY_MAIN_CHECKOUT"))
	B = f"{M}/factory/bin"
	P = stations.project_name(M)
	tz = cfg.get("FACTORY_TZ") or "UTC"
	repo = cfg.get("FACTORY_REPO")
	table = stations.load(ctx.factory_dir / "stations.tsv")
	existing = orca.automations() or {}
	# The machine-wide gate (~/.orca/bin/slot.sh): spaces out run starts, blocks when the machine is overloaded.
	# Stations mode: an intraday job that misses its time is skipped (grace 10 minutes); daily/weekly jobs catch up and wait their turn (--wait).
	slot = slot or Path.home() / ".orca" / "bin" / "slot.sh"
	bot_settings(bots or Path.home() / ".orca" / "bots", {st.bot for st in table} | {NHIP_BOT}, guard_command(B), say)

	def rm_auto(name: str) -> None:
		id_ = find_id(existing, name)
		if not id_:
			return
		if not orca.remove(id_):
			raise SetupError(f"could not remove {name}")
		say(f"removed {name}")

	def mk(st: stations.Station, link: stations.Link, name: str, pre: str) -> None:
		prompt = stations.run_prompt(P, M, repo, st.section, st.task)
		if slot.is_file():
			pre = _script(str(slot), *(["--wait"] if st.grace > 10 else []), *([pre] if pre else []))
		args = dict(agent="codex" if link.label == "codex" else "claude", model=link.model, effort=st.effort, prompt=prompt,
			timezone=tz, trigger=st.cron, precheck=pre, grace=st.grace)
		id_ = find_id(existing, name)
		if id_:
			res, verb = orca.edit(id_, **args), "updated"
		else:
			res, verb = orca.create(bot=st.bot, name=name, **args), "created"
		if not res.ok:
			raise SetupError(f"could not {'update' if id_ else 'create'} {name}: {res.err.strip()[:300]}")
		say(f"{verb} {name}")

	if mode == "nhip":
		# Remove the old station automations first, then turn on Nhịp, so two schedules never dispatch at once.
		for st in table:
			for name in station_names(P, st):
				rm_auto(name)
		seed()  # stations without a .slot get the latest slot: a job the old schedule just ran is not dispatched again
		name = nhip_name(P)
		id_ = find_id(existing, name)
		state = str(ctx.state_dir).replace("\\", "/") if host.WINDOWS else str(ctx.state_dir)
		args = dict(agent="claude", model="sonnet", effort="low", trigger="*/5 * * * *", timezone=tz,
			prompt=alarm_prompt(P, M, state, f"{B}/{stations.LAUNCHER}", cfg.get("FACTORY_CHAT_LANGUAGE")),
			precheck=precheck_command(B), grace=10)
		if id_:
			res, verb = orca.edit(id_, **args), "updated"
		else:
			res, verb = orca.create(bot=NHIP_BOT, name=name, **args), "created"
		if not res.ok:
			raise SetupError(f"could not {'update' if id_ else 'create'} {name}: {res.err.strip()[:300]}")
		say(f"{verb} {name}")
		return

	# stations: disable and remove Nhịp -> remove one-off runs "<project> · <station> · dd/mm HH:MM" not yet run -> clear leases -> recreate each station.
	id_ = find_id(existing, nhip_name(P))
	if id_:
		if not orca.disable(id_).ok:
			raise SetupError(f"could not disable {nhip_name(P)}")
		rm_auto(nhip_name(P))
	for o in list(walk(existing)):
		n = o.get("name") or ""
		if o.get("once") is not None and n.startswith(f"{P} · ") and _PENDING_RUN.search(n) and o.get("lastRunAt") is None:
			if not orca.remove(str(o.get("id"))):
				raise SetupError(f"could not remove pending run {o.get('id')}")
			say(f"removed pending run {o.get('id')}")
	for f in (ctx.state_dir / "nhip").glob("*.lease"):
		f.unlink(missing_ok=True)
	launcher = f"{B}/{stations.LAUNCHER}"
	for st in table:
		labels = ",".join(c.label for c in st.chain)
		direct = bool(st.precheck) and st.precheck[0] == "factory"  # `factory <command>` runs through the launcher, not Git's bash
		if direct:
			script, args = launcher, st.precheck[1:]
		else:
			script, args = (f"{B}/{st.precheck[0]}", st.precheck[1:]) if st.precheck else ("", ())
		for link, name in zip(st.chain, station_names(P, st)):
			if len(st.chain) > 1:  # `factory lane` decides whether this model has its turn, then runs the station's precheck
				cmd = " ".join([f'"{launcher}"', "lane", labels, link.label, *([f'"{script}"', *args] if script else [])])
			elif direct:
				cmd = " ".join([f'"{script}"', *args])
			else:
				cmd = _script(script, *args) if script else ""
			mk(st, link, name, cmd)
