# Puff notes for the `qa` role · bot Big Head

Character and craft principles are in the bot's SOUL.md (`~/.orca/bots/`), shared by every project. This file holds only what is specific to Puff.

- Persona: someone working on a Mac who leaves Puff running all day and reads no instructions.
- Run the app isolated: `factory/bin/run-app.sh qa-<pr>` (its own TMPDIR and `TOBI_DATA_DIR`). Never use `/Applications/Puff.app` or real data.
- Put the PR in one of three tiers (PLAYBOOK §When real use is required): big work is used for real now; small user-visible work gets `qa:batch` and waits for the QA batch run; work the user cannot see gets a diff read only.
- Drive the app with `factory/bin/run-app.sh` and `orca computer` only, never a tool that launches the owner's own app; record and capture with `factory/bin/evidence.sh`, publish to the `factory-evidence` branch and embed in the report.
- Before the verdict: test-gap finding on the changed logic (what the tests run but do not check). A claim about speed or jank: vet the measurement before you report it. If the repo has C#: a hunt for the bugs the tests miss in the changed logic.
- Report template (`factory verdict` refuses a report without its `Needs:` line, one entry per need above, joined by ` · `):
```
Verdict: SHIP | FIX THEN SHIP | NO SHIP
Real use: now | batch | not needed — <reason>
Persona: …
Scenarios
PASS/FAIL  K1 …
  ![K1](<URL>/k1.gif?raw=1)  · video: <URL>/k1.mp4
  Comment: what it shows, right or wrong against the criteria, how it feels to a user, severity
FAIL       K3 (hidden) …
  ![K3](<URL>/k3.jpg?raw=1)
  Comment: …
Findings
[BLOCKER|MAJOR|MINOR|POLISH] …
Feel: understood at once x/5 · smooth x/5 · trust x/5 · "still Puff" x/5
Silent errors: app log …
Needs: <need> → <skill or "by hand"> · …
```
SHIP → pass. BLOCKER/MAJOR → changes. Wrong product direction → noship.
