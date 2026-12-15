// The panel <-> worker contract, declared once: plugin/panel.tsx and plugin/worker.ts both read it.
import type { BotState, Check, Editable, Job, JobKind, Live, RepoInfo } from './core'
export {}

export type Overview = {
  repo: RepoInfo | null
  lines: string[]
  bots: BotState[]
  live: Live | null
  jobs: Job[]
}

declare module 'orca' {
  interface PluginRequests {
    /** Repositories Orca knows, to pick from. */
    'repos.list': { output: { repos: { name: string; path: string }[] } }
    /** Everything the panel shows for one repository (or none yet). */
    'overview.get': { input: { repo: string }; output: Overview }
    'checks.get': { output: { checks: Check[] } }
    'file.get': { input: { repo: string; name: Editable }; output: { text: string | null } }
    'file.save': { input: { repo: string; name: Editable; text: string }; output: { ok: boolean; problems: string[] } }
    /** Starts install.sh, `factory test`, setup-github.sh or `factory setup-bots`; progress comes as `job.changed`. */
    'job.start': { input: { repo: string; kind: JobKind; line?: string }; output: Job }
    'bots.prompt': { output: { prompt: string } }
    'bots.applySouls': { output: { applied: string[]; skipped: string[]; kept: string[]; unreadable: string[] } }
    'live.pause': { input: { repo: string; paused: boolean }; output: Live }
  }
  interface PluginPanelEvents {
    'job.changed': Job
  }
}
