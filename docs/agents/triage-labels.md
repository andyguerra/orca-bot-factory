# Triage Labels

The skills speak in terms of five canonical triage roles. This repo maps them onto the factory's own labels (`lines/dev/bin/setup-github.sh`), so no separate triage labels exist.

| Label in mattpocock/skills | Label in our tracker  | Meaning                                  |
| -------------------------- | --------------------- | ---------------------------------------- |
| `needs-triage`             | `factory:idea`        | Discussed, not decided                   |
| `needs-info`               | `factory:needs-human` | Needs the owner to decide or answer      |
| `ready-for-agent`          | `factory:ready`       | Approved, waiting for a builder bot      |
| `ready-for-human`          | `factory:needs-human` | Needs the owner                          |
| `wontfix`                  | `wontfix`             | Will not be actioned                     |

When a skill mentions a role (e.g. "apply the AFK-ready triage label"), use the corresponding label string from this table.

`factory:ready` puts the issue in front of the factory's builder bots. Give it exactly one stage label, plus `size:S` or `size:M` and `builder:opus`, as `lines/dev/PLAYBOOK.md` (Navigator, step 2) requires. This install has one builder, on Opus, for every size: an issue labelled `builder:sonnet` is never built here. Remove `factory:idea` when moving an issue to `factory:ready`.
