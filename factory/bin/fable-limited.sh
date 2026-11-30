#!/usr/bin/env bash
# exit 0 when Claude Fable is out of limit, exit 1 when usable (prints why to stderr).
# Reads rejected "rate_limit_info" records in the latest Claude Code sessions (~/.claude/projects), the account the bots share.
# - A reset time (resetsAt) in the future: out of limit until then.
# - No reset time: treated as out for FACTORY_CODEX_PROBE_MIN minutes from the record, then Fable gets one retry run.
# Only records about Fable ("your Fable limit") or the account-wide limit ("hit your limit") count.
. "$(dirname "$0")/../config.sh" 2>/dev/null || true
probe_min="${FACTORY_CODEX_PROBE_MIN:-60}"
exec python3 -I - "$probe_min" <<'PY'
import sys, os, json, glob, time, datetime
probe = int(sys.argv[1]) * 60
now = time.time()
files = [f for f in glob.glob(os.path.expanduser("~/.claude/projects/*/*.jsonl")) if now - os.path.getmtime(f) < 8 * 86400]
files = sorted(files, key=os.path.getmtime, reverse=True)[:200]
best = None  # (time recorded, expiry time)
for f in files:
    with open(f, errors="ignore") as fh:
        for line in fh:
            if '"rate_limit_info"' not in line or '"rejected"' not in line: continue
            if "your Fable limit" not in line and "hit your limit" not in line: continue
            try: ev = json.loads(line)
            except Exception: continue
            stack = [ev]; rli = None
            while stack:
                o = stack.pop()
                if isinstance(o, dict):
                    if isinstance(o.get("rate_limit_info"), dict): rli = o["rate_limit_info"]; break
                    stack.extend(o.values())
                elif isinstance(o, list): stack.extend(o)
            if not rli or rli.get("status") != "rejected": continue
            try: at = datetime.datetime.fromisoformat(ev.get("timestamp", "").replace("Z", "+00:00")).timestamp()
            except Exception: at = os.path.getmtime(f)
            until = rli.get("resetsAt") or (at + probe)
            if best is None or at > best[0]: best = (at, until)
hm = lambda t: time.strftime('%d/%m %H:%M', time.localtime(t))
if best and best[1] > now:
    print(f"fable out of limit until {hm(best[1])}", file=sys.stderr); sys.exit(0)
print("fable usable", file=sys.stderr); sys.exit(1)
PY
