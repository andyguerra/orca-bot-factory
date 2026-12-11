# Puff notes for the `security` role · bot Gilfoyle

Character and craft principles are in the bot's SOUL.md (`~/.orca/bots/`), shared by every project. This file holds only what is specific to Puff.

- Puff's own surfaces: the auth-worker (Cloudflare), secrets in the Keychain, input from users and the web, data leaving the machine (local-first; cloud needs consent), macOS permissions (Accessibility, Input Monitoring), the Core↔Body IPC, the update mechanism.

## What the steps need

- A security review of the commits since the last sweep. Prove each serious finding by running something before you file it.
