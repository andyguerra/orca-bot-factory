// What the Bot Factory panel does, as plain functions over a repository folder: look at it, install the
// factory into it, edit its config, bring the bot team up and start or pause the scheduler.
// Commands run the factory's own scripts (install.sh, setup-github.sh, `factory <command>`) and the orca CLI; nothing here
// talks to the network itself. Tests point `Env` at a made-up home and a fake orca.
import { execFile, execFileSync, spawn } from 'node:child_process'
import * as fs from 'node:fs'
import * as os from 'node:os'
import * as path from 'node:path'
import { fileURLToPath } from 'node:url'

export type Env = {
  /** Where `~/.orca/bots` lives. */
  home: string
  /** The orca CLI. */
  orca: string
  /** This plugin's folder: install.sh, engine/, lines/, bots/. */
  src: string
}

export function defaultEnv(): Env {
  const app = '/Applications/Orca.app/Contents/Resources/bin/orca'
  return {
    home: process.env.BOT_FACTORY_HOME || os.homedir(),
    orca: process.env.ORCA || (fs.existsSync(app) ? app : 'orca'),
    src: path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
  }
}

const WIN = process.platform === 'win32'
// Orca starts the worker with a minimal PATH; on macOS gh, jq and a Homebrew python3 live in these folders.
const MAC_PATH = process.platform === 'darwin'
  ? ['/opt/homebrew/bin', '/usr/local/bin', '/usr/bin', '/bin', '/usr/sbin', '/sbin', process.env.PATH ?? ''].join(path.delimiter)
  : null
const read = (f: string) => {
  try {
    return fs.readFileSync(f, 'utf8')
  } catch {
    return null
  }
}

const childEnv = (extra: Record<string, string> = {}) => ({ ...process.env, ...(MAC_PATH && { PATH: MAC_PATH }), ...extra })

/** On Windows a .cmd runs only through cmd.exe, so it goes there as one quoted line (no Windows path holds a double quote). */
function launch(cmd: string, args: string[]): [string, string[], { shell?: boolean }] {
  if (WIN && /\.(cmd|bat)$/i.test(cmd)) return [[cmd, ...args].map((a) => `"${a}"`).join(' '), [], { shell: true }]
  return [cmd, args, {}]
}

/** Runs a short command; never throws. */
export function run(cmd: string, args: string[], cwd?: string, timeoutMs = 15_000): Promise<{ code: number; out: string }> {
  const [c, a, o] = launch(cmd, args)
  return new Promise((resolve) => {
    execFile(c, a, { ...o, cwd, timeout: timeoutMs, env: childEnv(), maxBuffer: 4 << 20 }, (err, stdout, stderr) => {
      const code = err ? (typeof (err as { code?: unknown }).code === 'number' ? ((err as { code: number }).code) : 127) : 0
      resolve({ code, out: (String(stdout) + String(stderr)).trim() })
    })
  })
}

// ---------- the repository ----------

export type RepoInfo = {
  path: string
  ok: boolean
  problem?: string
  name: string
  slug: string | null
  base: string | null
  /** `managed` is false for a factory/ that install.sh did not write (the panel then never overwrites it). */
  installed: { engine: string; line: string; managed: boolean } | null
  /** Files the dev line needs in the repo, missing ones listed. */
  missing: string[]
  /** factory/ has changes not committed, or is not on origin/<base> yet. */
  uncommitted: boolean
  notPushed: boolean
}

export async function repoInfo(repo: string): Promise<RepoInfo> {
  const info: RepoInfo = { path: repo, ok: false, name: path.basename(repo), slug: null, base: null, installed: null, missing: [], uncommitted: false, notPushed: false }
  if (!repo || !path.isAbsolute(repo) || !fs.existsSync(repo)) return { ...info, problem: 'No such folder.' }
  const top = await run('git', ['-C', repo, 'rev-parse', '--show-toplevel'])
  if (top.code) return { ...info, problem: 'Not a git repository.' }
  if (fs.realpathSync(top.out) !== fs.realpathSync(repo)) return { ...info, problem: `Pick the repository's top folder: ${top.out}` }
  const url = (await run('git', ['-C', repo, 'remote', 'get-url', 'origin'])).out
  const m = /github\.com[:/]([^/]+\/[^/]+?)(\.git)?$/.exec(url)
  info.slug = m ? m[1] : null
  const head = await run('git', ['-C', repo, 'symbolic-ref', '--quiet', '--short', 'refs/remotes/origin/HEAD'])
  info.base = head.code ? null : head.out.replace(/^origin\//, '')
  if (!info.base)
    for (const b of ['main', 'master'])
      if (!(await run('git', ['-C', repo, 'rev-parse', '--verify', '--quiet', `refs/remotes/origin/${b}`])).code) {
        info.base = b
        break
      }
  const ver = read(path.join(repo, 'factory', '.factory-version'))
  if (ver) {
    const v = Object.fromEntries(ver.trim().split('\n').map((l) => l.split(' ') as [string, string]))
    info.installed = { engine: v.engine ?? '?', line: v.line ?? '?', managed: true }
  } else if (fs.existsSync(path.join(repo, 'factory', 'bin', 'lib.sh'))) {
    const line = /^FACTORY_LINE="?(\w+)"?/m.exec(read(path.join(repo, 'factory', 'config.sh')) ?? '')
    info.installed = { engine: 'its own copy', line: line ? line[1] : '?', managed: false }
  }
  if (info.installed?.line === 'dev')
    info.missing = ['tools/dev/verify.sh', 'AGENTS.md', '.github/ISSUE_TEMPLATE/factory.md'].filter((f) => !fs.existsSync(path.join(repo, f)))
  if (info.installed) {
    info.uncommitted = Boolean((await run('git', ['-C', repo, 'status', '--porcelain', '--', 'factory'])).out)
    if (info.base) {
      const onBase = await run('git', ['-C', repo, 'cat-file', '-e', `origin/${info.base}:factory/config.sh`])
      const diff = await run('git', ['-C', repo, 'diff', '--quiet', `origin/${info.base}`, 'HEAD', '--', 'factory'])
      info.notPushed = onBase.code !== 0 || diff.code !== 0
    }
  }
  info.ok = Boolean(info.slug)
  if (!info.slug) info.problem = 'The repository needs a GitHub remote named origin.'
  return info
}

// ---------- what this machine has ----------

export type Check = { id: string; label: string; ok: boolean; detail: string; fix?: string; optional?: boolean }

export async function checks(env: Env): Promise<Check[]> {
  const has = async (cmd: string, args: string[]) => run(cmd, args)
  const [gh, auth, jq, git, py, orca, claude, codex] = await Promise.all([
    has('gh', ['--version']),
    has('gh', ['auth', 'status']),
    has('jq', ['--version']),
    has('git', ['--version']),
    WIN ? has('py', ['-3', '--version']).then((r) => (r.code ? has('python', ['--version']) : r)) : has('python3', ['--version']),
    has(env.orca, ['status', '--json']),
    has('claude', ['--version']),
    has('codex', ['--version'])
  ])
  const first = (s: string) => s.split('\n')[0].slice(0, 120)
  const fix = WIN
    ? { gh: 'winget install GitHub.cli', jq: 'winget install jqlang.jq', git: 'winget install Git.Git', py: 'winget install Python.Python.3.13', orca: 'Keep Orca open; the CLI is in %LOCALAPPDATA%\\Programs\\orca\\resources\\bin' }
    : { gh: 'brew install gh', jq: 'brew install jq', git: 'xcode-select --install', py: 'xcode-select --install', orca: 'Keep Orca open; the CLI is in Orca.app/Contents/Resources/bin' }
  return [
    { id: 'gh', label: 'GitHub CLI', ok: !gh.code, detail: gh.code ? 'not found' : first(gh.out), fix: fix.gh },
    { id: 'gh-auth', label: 'GitHub sign-in', ok: !auth.code, detail: auth.code ? 'not signed in' : 'signed in', fix: 'gh auth login, then gh auth refresh -s project' },
    { id: 'jq', label: 'jq', ok: !jq.code, detail: jq.code ? 'not found' : first(jq.out), fix: fix.jq },
    { id: 'git', label: 'git', ok: !git.code, detail: git.code ? 'not found' : first(git.out), fix: fix.git },
    { id: 'python3', label: 'Python 3', ok: !py.code, detail: py.code ? 'not found' : first(py.out), fix: fix.py },
    { id: 'orca', label: 'Orca CLI', ok: !orca.code, detail: orca.code ? 'cannot reach Orca' : env.orca, fix: fix.orca },
    { id: 'claude', label: 'Claude Code', ok: !claude.code, detail: claude.code ? 'not found' : first(claude.out), fix: 'Install Claude Code and sign in', optional: true },
    { id: 'codex', label: 'Codex', ok: !codex.code, detail: codex.code ? 'not found (remove codex: models from stations.tsv)' : first(codex.out), optional: true }
  ]
}

export function lines(env: Env): string[] {
  try {
    return fs.readdirSync(path.join(env.src, 'lines')).filter((d) => fs.existsSync(path.join(env.src, 'lines', d, 'stations.tsv'))).sort()
  } catch {
    return []
  }
}

// ---------- config files ----------

export const EDITABLE = ['config.sh', 'stations.tsv'] as const
export type Editable = (typeof EDITABLE)[number]

export function readFactoryFile(repo: string, name: Editable): string | null {
  return read(path.join(repo, 'factory', name))
}

/** Problems with a station table: each row has 10 tab-separated columns and a known precheck. */
export function stationProblems(text: string, repo?: string): string[] {
  const out: string[] = []
  const keys = new Set<string>()
  text.split('\n').forEach((l, i) => {
    if (!l.trim() || l.startsWith('#')) return
    const c = l.split('\t')
    if (c.length !== 10) return void out.push(`line ${i + 1}: ${c.length} columns, needs 10 separated by tabs`)
    if (keys.has(c[0])) out.push(`line ${i + 1}: key ${c[0]} is used twice`)
    keys.add(c[0])
    if (c[5].trim().split(/\s+/).length !== 5) out.push(`line ${i + 1}: schedule "${c[5]}" needs 5 cron fields`)
    if (repo && c[7] !== '-' && !fs.existsSync(path.join(repo, 'factory', 'bin', c[7].split(' ')[0])))
      out.push(`line ${i + 1}: precheck ${c[7]} is not in factory/bin`)
  })
  return out
}

export function writeFactoryFile(repo: string, name: Editable, text: string): { ok: boolean; problems: string[] } {
  if (!EDITABLE.includes(name)) return { ok: false, problems: ['not an editable file'] }
  const problems = name === 'stations.tsv' ? stationProblems(text, repo) : []
  if (problems.length) return { ok: false, problems }
  const f = path.join(repo, 'factory', name)
  if (!fs.existsSync(f)) return { ok: false, problems: ['install the factory first'] }
  fs.writeFileSync(f + '.tmp', text.endsWith('\n') ? text : text + '\n')
  fs.renameSync(f + '.tmp', f)
  return { ok: true, problems: [] }
}

// ---------- the bot team ----------

export type TeamBot = { name: string; folder: string; role: string; purpose: string }
export type BotState = TeamBot & {
  /** Its folder in ~/.orca/bots, when Orca has it. */
  home: string | null
  soul: 'factory' | 'other' | 'none'
  /** Station keys in this repo's table that run on it. */
  stations: string[]
}

export function team(env: Env): TeamBot[] {
  const t = JSON.parse(read(path.join(env.src, 'bots', 'team.json')) ?? '{"bots":[]}')
  return Array.isArray(t.bots) ? t.bots : []
}

/** The bots Orca has on this machine: name → folder. */
export function orcaBots(env: Env): Map<string, string> {
  const out = new Map<string, string>()
  const dir = path.join(env.home, '.orca', 'bots')
  let names: string[] = []
  try {
    names = fs.readdirSync(dir)
  } catch {
    return out
  }
  for (const d of names) {
    try {
      const j = JSON.parse(fs.readFileSync(path.join(dir, d, 'bot.json'), 'utf8'))
      if (typeof j.name === 'string') out.set(j.name.toLowerCase(), path.join(dir, d))
    } catch {
      /* not a bot */
    }
  }
  return out
}

export function botStates(env: Env, repo?: string): BotState[] {
  const have = orcaBots(env)
  const table = repo ? readFactoryFile(repo, 'stations.tsv') ?? '' : ''
  const byBot = new Map<string, string[]>()
  for (const l of table.split('\n')) {
    if (!l.trim() || l.startsWith('#')) continue
    const c = l.split('\t')
    if (c.length > 1) byBot.set(c[1].toLowerCase(), [...(byBot.get(c[1].toLowerCase()) ?? []), c[0]])
  }
  return team(env).map((b) => {
    const home = have.get(b.name.toLowerCase()) ?? null
    const mine = read(path.join(env.src, 'bots', b.folder, 'SOUL.md'))
    const theirs = home ? read(path.join(home, 'SOUL.md')) : null
    return { ...b, home, soul: theirs === null ? 'none' : theirs === mine ? 'factory' : 'other', stations: byBot.get(b.name.toLowerCase()) ?? [] }
  })
}

const q = (s: string) => `"${s.replace(/(["\\$`])/g, '\\$1')}"`

/** What to paste into any Orca bot's chat so it offers the missing bots as cards. */
export function botPrompt(env: Env, names?: string[]): string {
  const want = botStates(env).filter((b) => !b.home && (!names || names.includes(b.name)))
  if (!want.length) return ''
  const cmds = want.map((b) => `${env.orca} bot create --offer --name ${q(b.name)} --purpose ${q(b.purpose)}`)
  return [
    `Please offer me these ${want.length} bots for my Orca Bot Factory team, one card each, by running these commands exactly as written. Do not change the names. Then stop; I will press Create bot on each card.`,
    '',
    ...cmds
  ].join('\n')
}

/** Copies the factory soul over each existing bot's SOUL.md (the old one kept once as SOUL.orig.md). */
export function applySouls(env: Env): { applied: string[]; skipped: string[] } {
  const applied: string[] = []
  const skipped: string[] = []
  for (const b of botStates(env)) {
    if (!b.home) {
      skipped.push(b.name)
      continue
    }
    if (b.soul === 'factory') continue
    const target = path.join(b.home, 'SOUL.md')
    const keep = path.join(b.home, 'SOUL.orig.md')
    if (fs.existsSync(target) && !fs.existsSync(keep)) fs.copyFileSync(target, keep)
    fs.copyFileSync(path.join(env.src, 'bots', b.folder, 'SOUL.md'), target)
    applied.push(b.name)
  }
  return { applied, skipped }
}

// ---------- live ----------

export type Live = { automation: string | null; enabled: boolean; paused: boolean; lastTick: string | null }

export async function stateDir(repo: string): Promise<string | null> {
  const r = await run('git', ['-C', repo, 'rev-parse', '--path-format=absolute', '--git-common-dir'])
  return r.code ? null : path.join(r.out, 'factory')
}

export async function live(env: Env, repo: string): Promise<Live> {
  const st = await stateDir(repo)
  const name = `${path.basename(repo)} · Nhịp`
  const out: Live = { automation: null, enabled: false, paused: false, lastTick: null }
  const r = await run(env.orca, ['automations', 'list', '--json'])
  try {
    const list = JSON.parse(r.out).result?.automations ?? JSON.parse(r.out).result ?? []
    const a = (Array.isArray(list) ? list : []).find((x: { name?: string }) => x.name === name)
    if (a) ((out.automation = a.id), (out.enabled = a.enabled !== false))
  } catch {
    /* Orca not reachable */
  }
  if (st) {
    out.paused = fs.existsSync(path.join(st, 'nhip', 'paused'))
    const t = read(path.join(st, 'nhip', 'last'))?.trim() || ''
    // tick.sh writes epoch seconds; show a readable UTC time.
    out.lastTick = /^\d{9,}$/.test(t) ? new Date(Number(t) * 1000).toISOString().slice(0, 16).replace('T', ' ') + ' UTC' : t || null
  }
  return out
}

export async function setPaused(repo: string, paused: boolean): Promise<void> {
  const st = await stateDir(repo)
  if (!st) throw Object.assign(new Error('not a git repository'), { code: 'invalid_params' })
  const f = path.join(st, 'nhip', 'paused')
  fs.mkdirSync(path.dirname(f), { recursive: true })
  if (paused) fs.writeFileSync(f, new Date().toISOString() + ' paused from the Bot Factory panel\n')
  else fs.rmSync(f, { force: true })
}

// ---------- long commands, streamed ----------

export type JobKind = 'install' | 'tests' | 'github' | 'golive'
export type Job = { id: string; kind: JobKind; repo: string; started: number; done: boolean; code: number | null; out: string }

const MAX_OUT = 200_000

/** The bash that runs install.sh and setup-github.sh. On Windows that is Git for Windows' bash.exe, never
 *  System32's bash.exe, which starts WSL (the same search as find_bash in engine/py/factory/host.py). */
export function findBash(): string {
  if (process.env.FACTORY_BASH) return process.env.FACTORY_BASH
  if (!WIN) return 'bash'
  let exec = '' // <Git>/mingw64/libexec/git-core
  try {
    exec = execFileSync('git', ['--exec-path'], { timeout: 15_000 }).toString().trim()
  } catch {
    /* no git on PATH */
  }
  const roots = [exec && path.resolve(exec, '..', '..', '..'), ...['ProgramFiles', 'ProgramW6432', 'LOCALAPPDATA'].flatMap((v) => (process.env[v] ? [path.join(process.env[v]!, 'Git'), path.join(process.env[v]!, 'Programs', 'Git')] : []))]
  const found = roots.filter(Boolean).map((r) => path.join(r, 'bin', 'bash.exe')).find((f) => fs.existsSync(f))
  if (!found) throw new Error("Git for Windows' bash.exe not found; install Git for Windows or set FACTORY_BASH")
  return found
}

/** The command a job runs: [program, args, cwd]. Factory steps go through `factory <command>` (factory.cmd on Windows). */
export function jobCommand(env: Env, kind: JobKind, repo: string, line = 'dev'): [string, string[], string] {
  const factory = (...args: string[]): [string, string[], string] =>
    WIN ? [path.join(repo, 'factory', 'bin', 'factory.cmd'), args, repo] : ['bash', [path.join(repo, 'factory', 'bin', 'factory'), ...args], repo]
  switch (kind) {
    case 'install':
      return [findBash(), [path.join(env.src, 'install.sh'), '--line', line, repo], repo]
    case 'tests':
      return factory('test')
    case 'github':
      return [findBash(), [path.join(repo, 'factory', 'bin', 'setup-github.sh')], repo]
    case 'golive':
      return factory('setup-bots')
  }
}

export function startJob(env: Env, kind: JobKind, repo: string, onChange: (j: Job) => void, line?: string): Job {
  const [cmd, args, cwd] = jobCommand(env, kind, repo, line)
  const job: Job = { id: `${kind}-${Date.now().toString(36)}`, kind, repo, started: Date.now(), done: false, code: null, out: `$ ${[cmd, ...args].map((a) => (/\s/.test(a) ? q(a) : a)).join(' ')}\n` }
  const [c, a, o] = launch(cmd, args)
  const p = spawn(c, a, { ...o, cwd, env: childEnv({ ORCA: env.orca }) })
  let timer: NodeJS.Timeout | null = null
  const tell = () => {
    if (timer) return
    timer = setTimeout(() => ((timer = null), onChange({ ...job })), 250)
  }
  const add = (b: Buffer) => {
    job.out = (job.out + b.toString()).slice(-MAX_OUT)
    tell()
  }
  p.stdout.on('data', add)
  p.stderr.on('data', add)
  p.on('error', (e) => add(Buffer.from(`\n${e.message}\n`)))
  p.on('close', (code) => {
    if (timer) clearTimeout(timer)
    timer = null
    job.done = true
    job.code = code ?? 1
    onChange({ ...job })
  })
  return job
}
