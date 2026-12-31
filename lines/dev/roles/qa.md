# Project notes for the `qa` role · bot Big Head

Character and craft principles are in the bot's SOUL.md (`~/.orca/bots/`), shared by every project. This file holds only what is specific to this project.

- Persona: a typical user of the app who reads no instructions.
- Start the app with `factory/bin/run-app.sh qa-<pr>`, then drive the app window in the background with `orca computer` only (except PLAYBOOK §QA step 3a, the real mouse with consent), never a tool that launches the owner's own app or touches real data.
- Check the change against the real artifact with the project's verification tool, if it has one: the repo's `AGENTS.md` names it in its "Verification tool" section; read only that section.
- Before the verdict: test-gap finding on changed C# logic (what the tests run but do not check); by hand in other languages. A claim about speed or jank: vet the measurement before you report it. If the repo has C#: a hunt for the bugs the tests miss in the changed logic.
- Verdict with `factory/bin/factory verdict <pr> qa <verdict> <file> <sha>`, `<sha>` as in `factory/RUN-line.md`, "the commit you check".
- Each file you give `factory post` (a defect, the polish issue, the QA batch report) ends with its own `Needs:` line too; `factory post` refuses a file without it.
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
Feel: understood at once x/5 · smooth x/5 · trust x/5
Silent errors: app log …
Needs: <need> → <skill or "by hand"> · …
```
SHIP → pass. BLOCKER/MAJOR → changes. Wrong product direction → noship. A security problem the PR brings in is at least MAJOR; one that `main` already has doesn't send back a PR that has nothing to do with it (`factory/RUN-line.md`, "a security problem").
