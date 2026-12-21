# Triage Labels

The skills speak in terms of five canonical triage roles. This repo maps them onto the factory's own labels (`lines/dev/bin/setup-github.sh`), so no separate triage labels exist.

| Label in mattpocock/skills | Label in our tracker  | Meaning                                  |
| -------------------------- | --------------------- | ---------------------------------------- |
| `needs-triage`             | `factory:idea`        | Discussed, not decided                   |
| `needs-info`               | `factory:needs-human` | Needs the owner to decide or answer      |
| `ready-for-agent`          | `factory:ready`       | Approved, waiting for a builder bot (the owner or Monica approves; see below) |
| `ready-for-human`          | `factory:needs-human` | Needs the owner                          |
| `wontfix`                  | `wontfix`             | Will not be actioned                     |

When a skill mentions a role (e.g. "apply the AFK-ready triage label"), use the corresponding label string from this table.

**Only the owner, or Monica once the owner hands approval to her, moves an issue to `factory:ready`** (`lines/dev/PLAYBOOK.md`, §Stages). A bot session that triages, with `/triage` or any other skill, stops at `factory:idea` or `factory:needs-human` and never applies `factory:ready` with `gh issue edit`. The line's own steps that file or move work to ready (Monica's shaped work, the design and architecture gates, the QA batch's defect issues) follow the PLAYBOOK, not this table.

`factory:ready` puts the issue in front of the factory's builder bots. When the owner or Monica applies it, give the issue exactly one stage label, plus `size:S` or `size:M` and `builder:opus`, as `lines/dev/PLAYBOOK.md` (Navigator, step 2) requires. This install has one builder, on Opus, for every size: an issue labelled `builder:sonnet` is never built here. Remove `factory:idea` when moving an issue to `factory:ready`.
