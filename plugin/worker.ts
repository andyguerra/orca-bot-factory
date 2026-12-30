// The Bot Factory worker: answers the panel by running this repository's own install script, the
// factory's scripts and the orca CLI on this machine (see plugin/core.ts). It sends nothing anywhere
// itself; the scripts it starts talk to GitHub through gh, as they do when you run them by hand.
import * as fs from 'node:fs'
import * as path from 'node:path'
import type { OrcaWorkerApi } from 'orca/worker'
import {
  applySouls, botPrompt, botStates, checks, defaultEnv, EDITABLE, lines, live, readFactoryFile, repoInfo,
  setPaused, startJob, writeFactoryFile, type Editable, type Env, type Job, type JobKind
} from './core'

const KINDS: JobKind[] = ['install', 'tests', 'github', 'golive']
const bad = (message: string) => Object.assign(new Error(message), { code: 'invalid_params' })

export function activateWith(orca: OrcaWorkerApi, env: Env): void {
  const jobs = new Map<string, Job>()
  const opened = new Map<string, string>() // repo and name -> the file the panel last got, which `factory settings init` may move
  const running = (repo: string) => [...jobs.values()].find((j) => j.repo === repo && !j.done)
  const repoArg = async (repo: unknown) => {
    if (typeof repo !== 'string' || !repo) throw bad('choose a repository')
    const info = await repoInfo(repo)
    if (!info.ok) throw bad(info.problem ?? 'not a usable repository')
    return info
  }
  const fileArg = (name: unknown): Editable => {
    if (!EDITABLE.includes(name as Editable)) throw bad('not an editable file')
    return name as Editable
  }

  orca.panels.handle('repos.list', async () => {
    try {
      if (!orca.host.has('project.list')) return { repos: [] }
      const r = await orca.host.call('project.list', {})
      // Only repos on this machine: the scripts run here. Orca marks them hostId "local" (or none).
      return { repos: r.projects.filter((p) => p.kind === 'git' && !p.hidden && (!p.hostId || p.hostId === 'local')).map((p) => ({ name: p.name, path: p.path })) }
    } catch (e) {
      orca.log(`project.list failed: ${e instanceof Error ? e.message : String(e)}`)
      return { repos: [] }
    }
  })

  orca.panels.handle('overview.get', async ({ repo }) => {
    // `factory status` takes seconds, so it runs alongside repoInfo's git calls; its answer counts only for an installed repo.
    const installed = Boolean(repo) && path.isAbsolute(repo) && fs.existsSync(path.join(repo, 'factory', 'bin'))
    const [info, lv] = await Promise.all([repo ? repoInfo(repo) : null, installed ? live(env, repo) : null])
    const state = info?.installed ? lv : null
    return {
      repo: info,
      lines: lines(env),
      bots: botStates(env, state?.ok ? state.stations : []),
      live: state,
      jobs: [...jobs.values()].filter((j) => j.repo === repo).slice(-6)
    }
  })

  orca.panels.handle('checks.get', async () => ({ checks: await checks(env) }))

  orca.panels.handle('file.get', async ({ repo, name }) => {
    await repoArg(repo)
    const f = await readFactoryFile(env, repo, fileArg(name))
    if (f.file) opened.set(`${repo}\n${name}`, f.file)
    return f
  })

  orca.panels.handle('file.save', async ({ repo, name, text }) => {
    await repoArg(repo)
    if (typeof text !== 'string' || text.length > 200_000) throw bad('text is too long')
    return writeFactoryFile(env, repo, fileArg(name), text, opened.get(`${repo}\n${name}`))
  })

  orca.panels.handle('job.start', async ({ repo, kind, line }) => {
    const info = await repoArg(repo)
    if (!KINDS.includes(kind)) throw bad('unknown job')
    if (running(repo)) throw Object.assign(new Error('another step is still running'), { code: 'conflict' })
    if (kind !== 'install' && !info.installed) throw bad('install the factory first')
    if (kind === 'install' && line && !lines(env).includes(line)) throw bad('unknown line')
    if (kind === 'install' && info.installed && !info.installed.managed) throw bad('this factory/ was not installed by Bot Factory; update it by hand')
    if (kind === 'golive' && info.hold) throw bad(info.hold)
    const job = startJob(env, kind, repo, (j) => {
      jobs.set(j.id, j)
      orca.panels.post('job.changed', j)
    }, line)
    jobs.set(job.id, job)
    return job
  })

  orca.panels.handle('bots.prompt', async () => ({ prompt: botPrompt(env) }))
  orca.panels.handle('bots.applySouls', async () => applySouls(env))

  orca.panels.handle('live.pause', async ({ repo, paused }) => {
    await repoArg(repo)
    await setPaused(env, repo, Boolean(paused))
    return live(env, repo)
  })
}

export default function activate(orca: OrcaWorkerApi): void {
  activateWith(orca, defaultEnv())
}
