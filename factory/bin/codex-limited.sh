#!/usr/bin/env bash
# exit 0 when Codex is out of limit/credit, exit 1 when usable (prints why to stderr).
# Reads every rate_limits record in the latest Codex sessions (~/.codex/sessions), the account the bots share.
# - A reset time in the future: out of limit until then.
# - Out of credit (no reset time): treated as out of limit for FACTORY_CODEX_PROBE_MIN minutes from that record;
#   past that time, let Codex try one run (the try writes a new record, so at most one failed run per interval).
. "$(dirname "$0")/../config.sh" 2>/dev/null || true
probe_min="${FACTORY_CODEX_PROBE_MIN:-60}"
exec python3 -I - "$probe_min" <<'PY'
import sys, os, json, glob, time, datetime
probe = int(sys.argv[1]) * 60
root = os.path.expanduser("~/.codex/sessions")
files = sorted(glob.glob(f"{root}/**/*.jsonl", recursive=True), key=os.path.getmtime, reverse=True)[:8]
now = time.time()
def ts(v):
    try: return datetime.datetime.fromisoformat(v.replace("Z", "+00:00")).timestamp()
    except Exception: return None
recs = []  # (time, rate_limits) from every record in the latest sessions
for f in files:
    with open(f, errors="ignore") as fh:
        for line in fh:
            if '"rate_limits"' not in line: continue
            try: ev = json.loads(line)
            except Exception: continue
            stack = [ev]; rl = None
            while stack:
                o = stack.pop()
                if isinstance(o, dict):
                    if isinstance(o.get("rate_limits"), dict): rl = o["rate_limits"]; break
                    stack.extend(o.values())
                elif isinstance(o, list): stack.extend(o)
            if rl is not None: recs.append((ts(ev.get("timestamp", "")) or os.path.getmtime(f), rl))
if not recs:
    print("no codex records, treating it as usable", file=sys.stderr); sys.exit(1)
recs.sort(key=lambda r: r[0])
hm = lambda t: time.strftime('%H:%M', time.localtime(t))
# 1) 5-hour / weekly window: take the newest record with window numbers. At ≥99% before the reset time means out until then.
win = next((r for r in reversed(recs) if r[1].get("primary") or r[1].get("secondary")), None)
if win:
    at, rl = win; until = 0
    for k in ("primary", "secondary"):
        w = rl.get(k) or {}
        if (w.get("used_percent") or 0) >= 99:
            r = w.get("resets_at") or ((at + w["resets_in_seconds"]) if w.get("resets_in_seconds") else at + probe)
            until = max(until, r)
    if until > now:
        print(f"codex out of limit until {hm(until)}", file=sys.stderr); sys.exit(0)
# 2) Refused with no reset time (e.g. out of credit): rest FACTORY_CODEX_PROBE_MIN minutes, then allow one retry run.
at, rl = recs[-1]
reached = rl.get("rate_limit_reached_type")
if reached:
    if now - at < probe:
        print(f"codex: {reached} (recorded at {hm(at)}); retry in {int((probe-(now-at))/60)+1} minutes", file=sys.stderr); sys.exit(0)
    print(f"codex: {reached} is older than {probe//60} minutes, allowing a retry", file=sys.stderr); sys.exit(1)
print("codex usable", file=sys.stderr); sys.exit(1)
PY
