// What the Bot Factory panel does, as plain functions over a repository folder: look at it, install the
// factory into it, edit its config, bring the bot team up and start or pause the scheduler.
// Commands run the factory's own scripts (install.sh, setup-github.sh, `factory <command>`) and the orca CLI; nothing here
// talks to the network itself. Tests point `Env` at a made-up home and a fake orca.
import { execFile, execFileSync, spawn } from 'node:child_process'
import { randomUUID } from 'node:crypto'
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

/** Orca starts the worker in its own install folder (Orca's src/main/plugins/workers/parent-process/plugin-host-process.ts),
 *  and Windows looks in the current folder before PATH, so a bare `orca` there is the app, Orca.exe. */
function windowsOrca(): string {
  const isCurrentFolder = (d: string) => path.relative(process.cwd(), d) === ''
  const onPath = (process.env.PATH ?? '').split(path.delimiter)
    .filter((d) => !isCurrentFolder(d))
    .map((d) => path.resolve(d, 'orca.exe'))
    .find((f) => fs.existsSync(f))
  return onPath ?? path.join(process.env.LOCALAPPDATA ?? '', 'Programs', 'orca', 'resources', 'bin', 'orca.exe')
}

export function defaultEnv(): Env {
  const app = '/Applications/Orca.app/Contents/Resources/bin/orca'
  return {
    home: process.env.BOT_FACTORY_HOME || os.homedir(),
    orca: process.env.ORCA || (WIN ? windowsOrca() : fs.existsSync(app) ? app : 'orca'),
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

/** On Windows a .cmd runs only through cmd.exe, so it goes there as one quoted line. cmd.exe still expands % and reads ^
 *  and " inside quotes, so a word holding one is refused: nothing from a path reaches that shell unchecked. */
export function launch(cmd: string, args: string[], win = WIN): [string, string[], { shell?: boolean }] {
  if (!win || !/\.(cmd|bat)$/i.test(cmd)) return [cmd, args, {}]
  const bad = [cmd, ...args].find((a) => /[%"^]/.test(a))
  if (bad !== undefined) throw new Error(`cmd.exe cannot be given ${bad} safely (it holds %, " or ^): rename the folder`)
  return [[cmd, ...args].map((a) => `"${a}"`).join(' '), [], { shell: true }]
}

/** Runs a short command; never throws. `out` is stdout and stderr together, `stdout` alone. */
export function run(cmd: string, args: string[], cwd?: string, timeoutMs = 15_000, extraEnv: Record<string, string> = {}): Promise<{ code: number; out: string; stdout: string }> {
  let launched: ReturnType<typeof launch>
  try {
    launched = launch(cmd, args)
  } catch (e) {
    return Promise.resolve({ code: 127, out: (e as Error).message, stdout: '' })
  }
  const [c, a, o] = launched
  return new Promise((resolve) => {
    execFile(c, a, { ...o, cwd, timeout: timeoutMs, env: childEnv(extraEnv), maxBuffer: 4 << 20 }, (err, stdout, stderr) => {
      const code = err ? (typeof (err as { code?: unknown }).code === 'number' ? ((err as { code: number }).code) : 127) : 0
      resolve({ code, out: (String(stdout) + String(stderr)).trim(), stdout: String(stdout) })
    })
  })
}

/** `factory <args>` of the repository's installed factory/ (factory.cmd on Windows): [program, args, cwd]. */
function factoryCommand(repo: string, ...args: string[]): [string, string[], string] {
  return WIN ? [path.join(repo, 'factory', 'bin', 'factory.cmd'), args, repo] : ['bash', [path.join(repo, 'factory', 'bin', 'factory'), ...args], repo]
}

/** The panel's only way into engine state (docs/adr/0001-plugin-engine-contract.md). */
function factory(env: Env, repo: string, ...args: string[]) {
  const [cmd, a, cwd] = factoryCommand(repo, ...args)
  return run(cmd, a, cwd, 60_000, { ORCA: env.orca })
}

/** An engine older than this panel answers a command it lacks with its general usage (exit 2). */
const older = (r: { code: number; out: string }) => r.code === 2 && r.out.includes('usage: factory <command>')
const updateIt = (repo: string) =>
  `factory/ is older than this panel: ${fs.existsSync(path.join(repo, 'factory', '.factory-version')) ? 'run Install to update it' : 'update factory/ by hand'}.`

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
  /** Why Go live waits: what station runs need and origin/<base> does not have. Null when nothing is in the way. */
  hold: string | null
  /** Commits and pushes the files `hold` names that are in the folder; null when there are none. */
  commitCommand: string | null
}

const VERIFY = 'tools/dev/verify.sh'
const TEMPLATE = '.github/ISSUE_TEMPLATE/factory.md'

/** The files in .factory/ that the factory reads: PROJECT_FILES and MOVED_ROLES in engine/py/factory/config.py. */
function rulesIn(repo: string): string[] {
  let notes: string[] = []
  try {
    // A note counts only under a station's name. Any other name is left out of the command the owner pastes, which quotes none.
    notes = fs.readdirSync(path.join(repo, '.factory', 'roles')).filter((f) => /^\w[\w.-]*\.md$/.test(f))
  } catch {
    /* no role notes */
  }
  return ['config.sh', 'project.env', ...notes.map((f) => `roles/${f}`)].map((f) => `.factory/${f}`).filter((f) => fs.existsSync(path.join(repo, f)))
}

/** Asks git what origin/<base> has: `git status` alone says nothing about a file an ignore rule covers. */
async function goLiveHold(repo: string, base: string | null, installed: { line: string; managed: boolean }): Promise<Pick<RepoInfo, 'hold' | 'commitCommand'>> {
  const inFolder = (f: string) => fs.existsSync(path.join(repo, f))
  const dev = installed.line === 'dev'
  const compared = ['factory', ...rulesIn(repo), ...(dev && inFolder(TEMPLATE) ? [TEMPLATE] : [])]
  const needed = [...compared, ...(dev ? [VERIFY] : [])]
  const probe = (f: string) => (f !== 'factory' ? f : installed.managed ? 'factory/.factory-version' : 'factory/bin/lib.sh')
  const onBase = base ? (await run('git', ['-C', repo, 'ls-tree', '-z', '--name-only', `origin/${base}`, ...needed.map(probe)])).stdout.split('\0') : []
  const differs = await Promise.all(compared.map(async (f) => {
    const [status, diff] = await Promise.all([
      run('git', ['-C', repo, 'status', '--porcelain', '--untracked-files=normal', '--', f]),
      run('git', ['-C', repo, 'diff', '--quiet', `origin/${base}`, 'HEAD', '--', f])
    ])
    if (status.out || !diff.code) return status.out ? 'here' : ''
    const ours = await run('git', ['-C', repo, 'diff', '--quiet', `origin/${base}...HEAD`, '--', f]) // since the two parted
    return ours.code ? 'here' : 'there'
  }))
  const behind = compared.filter((f, i) => differs[i] === 'there')
  const absent = needed.filter((f) => !onBase.includes(probe(f)) && !behind.includes(f))
  const changed = compared.filter((f, i) => differs[i] === 'here' && !absent.includes(f))
  if (!absent.length && !changed.length && !behind.length) return { hold: null, commitCommand: null }

  const main = base ? `origin/${base}` : 'The main branch on GitHub'
  const toWrite = absent.filter((f) => !inFolder(f))
  const toCommit = [...absent, ...changed].filter(inFolder)
  const hold = [
    absent.length ? `${main} does not have ${absent.join(', ')}.` : '',
    changed.length ? `Changes in ${changed.join(', ')} are not on ${main}.` : '',
    behind.length ? `${behind.join(', ')} changed on ${main}: pull first.` : '',
    toWrite.length ? `Write ${toWrite.join(', ')} first: it is not in the folder either.` : '',
    toCommit.length ? `Commit and push ${toCommit.join(', ')}.` : ''
  ].filter(Boolean).join(' ')
  if (!toCommit.length) return { hold, commitCommand: null }
  // On Windows forward slashes in double quotes read the same in PowerShell, cmd.exe and Git Bash.
  const at = `git -C ${WIN ? `"${repo.replace(/\\/g, '/')}"` : q(repo)}`
  const files = toCommit.filter((f) => f !== 'factory')
  return {
    hold,
    commitCommand: [
      ...(toCommit.includes('factory') ? [`${at} add factory`] : []),
      ...(files.length ? [`${at} add -f ${files.join(' ')}`] : []), // -f: an ignore rule may cover them
      `${at} commit -m "Add the bot factory"`,
      `${at} push`
    ].join('\n')
  }
}

export async function repoInfo(repo: string): Promise<RepoInfo> {
  const info: RepoInfo = { path: repo, ok: false, name: path.basename(repo), slug: null, base: null, installed: null, missing: [], hold: null, commitCommand: null }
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
    const v = Object.fromEntries(ver.trim().split(/\r?\n/).map((l) => l.split(' ') as [string, string]))
    info.installed = { engine: v.engine ?? '?', line: v.line ?? '?', managed: true }
  } else if (fs.existsSync(path.join(repo, 'factory', 'bin', 'lib.sh'))) {
    const line = /^FACTORY_LINE="?(\w+)"?/m.exec(read(path.join(repo, 'factory', 'config.sh')) ?? '')
    info.installed = { engine: 'its own copy', line: line ? line[1] : '?', managed: false }
  }
  if (info.installed?.line === 'dev') info.missing = [VERIFY, 'AGENTS.md', TEMPLATE].filter((f) => !fs.existsSync(path.join(repo, f)))
  if (info.installed) Object.assign(info, await goLiveHold(repo, info.base, info.installed))
  info.ok = Boolean(info.slug)
  if (!info.slug) info.problem = 'The repository needs a GitHub remote named origin.'
  return info
}

// ---------- what this machine has ----------

export type Check = { id: string; label: string; ok: boolean; detail: string; fix?: string; optional?: boolean }

export function orcaProblem(orca: string, r: { out: string; stdout: string }): string {
  try {
    const answer: unknown = JSON.parse(r.stdout)
    if (isObj(answer) && isObj(answer.error) && typeof answer.error.message === 'string') return answer.error.message
  } catch {
    /* no JSON answer */
  }
  const said = r.out.split(/\r?\n/)
  return said.find((l) => /error/i.test(l)) || said[0] || `${orca} did not start or did not answer`
}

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
    { id: 'orca', label: 'Orca CLI', ok: !orca.code, detail: orca.code ? `cannot reach Orca: ${orcaProblem(env.orca, orca).slice(0, 200)}` : env.orca, fix: fix.orca },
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

type Place = { file: string; pc: boolean; problems: string[] }
export type OpenFile = {
  text: string | null
  file: string | null
  pc: boolean
  problems: string[]
}

/** Reads what `factory settings --json` printed (schema 1), which it also prints when the settings are broken. */
export function parsePlace(text: string, repo: string, name: Editable): Place | { problem: string } {
  let s: unknown
  try {
    s = JSON.parse(text)
  } catch {
    return { problem: `factory settings printed no JSON: ${text.slice(0, 300)}` }
  }
  if (isObj(s) && typeof s.schema === 'number' && s.schema > 1) return { problem: 'factory/ is newer than this panel: update the plugin.' }
  const files = isObj(s) && s.schema === 1 && isObj(s.files) ? s.files : {}
  const { pc, stations } = files
  if (!isObj(s) || typeof stations !== 'string' || (pc !== null && typeof pc !== 'string') || !Array.isArray(s.problems))
    return { problem: `factory settings printed an answer this panel cannot read: ${text.slice(0, 300)}` }
  const problems = s.problems.filter(isObj).map((p) => `${p.on ? `${p.on} ` : ''}${p.file ? `${p.file}${p.line ? `:${p.line}` : ''}: ` : ''}${p.problem}`)
  const moved = Array.isArray(files.project) && files.project.some((f) => String(f).startsWith('.factory/'))
  if (name === 'config.sh' && pc === null && moved)
    return { problem: ["This PC has no settings of its own for this project. The project's rules are in .factory/ on the main branch and change through a pull request.", ...problems].join('\n') }
  if (name === 'config.sh') return { file: pc ?? path.join(repo, 'factory', name), pc: pc !== null, problems }
  return { file: stations, pc: pc !== null && path.dirname(stations) === path.dirname(pc), problems }
}

async function placeOf(env: Env, repo: string, name: Editable): Promise<Place | { problem: string }> {
  const r = await factory(env, repo, 'settings', '--json')
  if (older(r)) return { problem: updateIt(repo) }
  return r.stdout.trim() ? parsePlace(r.stdout, repo, name) : { problem: r.out || `factory settings failed (${r.code})` }
}

export async function readFactoryFile(env: Env, repo: string, name: Editable): Promise<OpenFile> {
  const at = await placeOf(env, repo, name)
  if ('problem' in at) return { text: null, file: null, pc: false, problems: [at.problem] }
  if (at.pc && !fs.existsSync(at.file)) return { ...at, text: '' }
  if (!at.pc && !EDITABLE.some((f) => fs.existsSync(path.join(repo, 'factory', f))))
    return { text: null, file: null, pc: false, problems: ['This PC has no settings for this project yet. Press Update in step 2, or run factory/bin/factory settings init.', ...at.problems] }
  const text = read(at.file)
  return { ...at, text, problems: text === null ? [`${at.file} cannot be read`, ...at.problems] : at.problems }
}

/** Writes the whole file at once, only after the engine's own check accepts it. `opened`: the file the text was read from. */
export async function writeFactoryFile(env: Env, repo: string, name: Editable, text: string, opened?: string): Promise<{ ok: boolean; problems: string[] }> {
  if (!EDITABLE.includes(name)) return { ok: false, problems: ['not an editable file'] }
  const at = await placeOf(env, repo, name)
  if ('problem' in at) return { ok: false, problems: [at.problem] }
  const f = at.file
  if (opened && opened !== f) return { ok: false, problems: [`${name} is now ${f}, and this text is from ${opened}: open the tab again`] }
  if (!at.pc && !fs.existsSync(f)) return { ok: false, problems: [`${f} does not exist`] }
  // A temp file of its own for each save, so saves that overlap never check or install each other's text.
  const tmp = `${f}.tmp-${randomUUID()}`
  fs.writeFileSync(tmp, text.endsWith('\n') ? text : text + '\n')
  const checker = name === 'stations.tsv' ? 'stations' : 'settings'
  const r = await factory(env, repo, checker, 'check', tmp)
  if (r.code) {
    fs.rmSync(tmp, { force: true })
    return { ok: false, problems: r.code === 1 && r.stdout.trim() ? r.stdout.trim().split('\n') : [r.out || `factory ${checker} check failed (${r.code})`] }
  }
  fs.renameSync(tmp, f)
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

const sameText = (a: string, b: string | null) => a.replace(/\r\n/g, '\n') === b?.replace(/\r\n/g, '\n')

/** `stations` is the repository's station table as `factory status` reports it. */
export function botStates(env: Env, stations: { key: string; bot: string }[] = []): BotState[] {
  const have = orcaBots(env)
  const byBot = new Map<string, string[]>()
  for (const s of stations) byBot.set(s.bot.toLowerCase(), [...(byBot.get(s.bot.toLowerCase()) ?? []), s.key])
  return team(env).map((b) => {
    const home = have.get(b.name.toLowerCase()) ?? null
    const mine = read(path.join(env.src, 'bots', b.folder, 'SOUL.md'))
    const theirs = home ? read(path.join(home, 'SOUL.md')) : null
    return { ...b, home, soul: theirs === null ? 'none' : sameText(theirs, mine) ? 'factory' : 'other', stations: byBot.get(b.name.toLowerCase()) ?? [] }
  })
}

const q = (s: string) => `"${s.replace(/(["\\$`])/g, '\\$1')}"`

/** What to paste into any Orca bot's chat so it offers the missing bots as cards. */
export function botPrompt(env: Env, names?: string[]): string {
  const want = botStates(env).filter((b) => !b.home && (!names || names.includes(b.name)))
  if (!want.length) return ''
  // On Windows a full path pasted into a chat breaks in Bash (backslashes); a bot's own shell finds orca on PATH
  // (Orca's src/main/cli/launchers/orca-cli-child-path.ts).
  const cmds = want.map((b) => `${WIN ? 'orca' : env.orca} bot create --offer --name ${q(b.name)} --purpose ${q(b.purpose)}`)
  return [
    `Please offer me these ${want.length} bots for my Orca Bot Factory team, one card each, by running these commands exactly as written. Do not change the names. Then stop; I will press Create bot on each card.`,
    '',
    ...cmds
  ].join('\n')
}

/** Copies the factory soul over each existing bot's SOUL.md. Every text it replaces stays in a backup of its own
 *  (SOUL.orig.md, SOUL.orig-2.md, ...), copied byte for byte and never overwritten; `kept` lists where each replaced
 *  text is. A SOUL.md that exists but cannot be read is left alone and named in `unreadable`. */
export function applySouls(env: Env): { applied: string[]; skipped: string[]; kept: string[]; unreadable: string[] } {
  const applied: string[] = []
  const skipped: string[] = []
  const kept: string[] = []
  const unreadable: string[] = []
  for (const b of botStates(env)) {
    if (!b.home) {
      skipped.push(b.name)
      continue
    }
    if (b.soul === 'factory') continue
    const target = path.join(b.home, 'SOUL.md')
    if (fs.existsSync(target)) {
      let old: Buffer
      try {
        old = fs.readFileSync(target)
      } catch {
        unreadable.push(b.name)
        continue
      }
      const backups = fs.readdirSync(b.home).filter((f) => /^SOUL\.orig(-\d+)?\.md$/.test(f)).map((f) => path.join(b.home!, f))
      let keep = backups.find((f) => {
        try {
          return fs.readFileSync(f).equals(old)
        } catch {
          return false
        }
      })
      if (!keep) {
        keep = path.join(b.home, 'SOUL.orig.md')
        for (let n = 2; fs.existsSync(keep); n++) keep = path.join(b.home, `SOUL.orig-${n}.md`)
        fs.copyFileSync(target, keep, fs.constants.COPYFILE_EXCL)
      }
      kept.push(keep)
    }
    fs.copyFileSync(path.join(env.src, 'bots', b.folder, 'SOUL.md'), target)
    applied.push(b.name)
  }
  return { applied, skipped, kept, unreadable }
}

// ---------- live ----------

export type Automation = { name: string; id: string; enabled: boolean }
/** The scheduler as `factory status --json` (schema 1) reports it, or why it could not be read. `scheduler` is
 *  FACTORY_SCHEDULER: 'stations' (one automation per station), else the default single scheduler, the only one that pauses.
 *  The plugin never names that default: its name is engine state (the guard in core.test.ts). */
export type Live =
  | { ok: true; scheduler: string; automations: Automation[] | null; paused: boolean; lastTick: string | null; stations: { key: string; bot: string }[] }
  | { ok: false; problem: string }

export async function live(env: Env, repo: string): Promise<Live> {
  const r = await factory(env, repo, 'status', '--json')
  if (older(r)) return { ok: false, problem: updateIt(repo) }
  if (r.code) return { ok: false, problem: r.out || `factory status failed (${r.code})` }
  return parseStatus(r.stdout)
}

const isObj = (x: unknown): x is Record<string, unknown> => typeof x === 'object' && x !== null && !Array.isArray(x)
/** `x` as a list of objects with these fields of these types, keeping only those fields; null for any other shape. */
const rows = (x: unknown, fields: Record<string, 'string' | 'boolean'>): Record<string, unknown>[] | null =>
  Array.isArray(x) && x.every((i) => isObj(i) && Object.entries(fields).every(([k, t]) => typeof i[k] === t))
    ? x.map((i) => Object.fromEntries(Object.keys(fields).map((k) => [k, i[k]])))
    : null

/** Reads what `factory status --json` printed (schema 1: factory/spec/factory-status-v1.schema.json). Fields it does
 *  not know are ignored, since schema 1 allows additive changes; any other shape is a problem, never a throw. */
export function parseStatus(text: string): Live {
  let s: unknown
  try {
    s = JSON.parse(text)
  } catch {
    return { ok: false, problem: `factory status printed no JSON: ${text.slice(0, 300)}` }
  }
  if (isObj(s) && typeof s.schema === 'number' && s.schema > 1) return { ok: false, problem: 'factory/ is newer than this panel: update the plugin.' }
  const bad: Live = { ok: false, problem: `factory status printed an answer this panel cannot read: ${text.slice(0, 300)}` }
  if (!isObj(s) || s.schema !== 1 || typeof s.scheduler !== 'string' || typeof s.paused !== 'boolean') return bad
  const automations = s.automations === null ? null : rows(s.automations, { name: 'string', id: 'string', enabled: 'boolean' })
  const stations = rows(s.stations, { key: 'string', bot: 'string' })
  const tick = s.last_tick === null ? null : Number.isInteger(s.last_tick) ? new Date((s.last_tick as number) * 1000) : undefined
  if ((s.automations !== null && !automations) || !stations || tick === undefined || (tick && isNaN(tick.getTime()))) return bad
  return {
    ok: true,
    scheduler: s.scheduler,
    automations: automations as Automation[] | null,
    paused: s.paused,
    lastTick: tick && tick.toISOString().slice(0, 16).replace('T', ' ') + ' UTC',
    stations: stations as { key: string; bot: string }[]
  }
}

export async function setPaused(env: Env, repo: string, paused: boolean): Promise<void> {
  const r = await factory(env, repo, paused ? 'pause' : 'resume')
  if (r.code) throw Object.assign(new Error(r.out || `factory ${paused ? 'pause' : 'resume'} failed`), { code: 'invalid_params' })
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
  switch (kind) {
    case 'install':
      return [findBash(), [path.join(env.src, 'install.sh'), '--line', line, repo], repo]
    case 'tests':
      return factoryCommand(repo, 'test')
    case 'github':
      return [findBash(), [path.join(repo, 'factory', 'bin', 'setup-github.sh')], repo]
    case 'golive':
      return factoryCommand(repo, 'setup-bots')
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
