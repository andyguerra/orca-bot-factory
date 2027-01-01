// The panel's steps on the made-up machine of fixture.ts.
import { execFileSync } from 'node:child_process'
import * as fs from 'node:fs'
import * as os from 'node:os'
import * as path from 'node:path'
import { assert, test } from 'orca/testing'
import {
  applySouls, botPrompt, botStates, defaultEnv, findBash, jobCommand, launch, live, orcaProblem, parsePlace, parseStatus, readFactoryFile, repoInfo, run, setPaused,
  startJob, writeFactoryFile,
  type Env, type Job
} from './core'
import { addOldFiles, git, makeMachine, SRC } from './fixture'

const pyc = (dir: string): string[] =>
  fs.readdirSync(dir, { recursive: true, encoding: 'utf8' }).filter((f) => f.endsWith('.pyc'))

const until = (env: Env, kind: Parameters<typeof startJob>[1], repo: string, line?: string) =>
  new Promise<Job>((resolve) => startJob(env, kind, repo, (j) => j.done && resolve(j), line))

test('looks at a repository before and after installing the dev line', async () => {
  const { env, repo, root } = makeMachine()
  try {
    assert.equal((await repoInfo(path.join(root, 'nope'))).problem, 'No such folder.')
    assert.equal((await repoInfo(root)).problem, 'Not a git repository.')
    let info = await repoInfo(repo)
    assert.deepEqual([info.ok, info.slug, info.base, info.installed], [true, 'acme/app', 'main', null])

    addOldFiles(repo)
    const job = await until(env, 'install', repo, 'dev')
    assert.equal(job.code, 0, job.out)
    info = await repoInfo(repo)
    assert.equal(info.installed?.line, 'dev')
    assert.deepEqual(info.missing, ['tools/dev/verify.sh', 'AGENTS.md'])
    assert.match(info.hold ?? '', /^origin\/main does not have factory, /)
    assert.doesNotMatch(`${info.hold} ${info.commitCommand}`, /\.factory\b/)
    assert.ok(fs.existsSync(path.join(repo, 'factory', 'spec', 'bot-run-log-v1.schema.json')))
    assert.equal(info.installed?.managed, true)
    // Tests and Go live run `factory <command>` from the installed factory (factory.cmd on Windows).
    for (const [kind, command] of [['tests', 'test'], ['golive', 'setup-bots']] as const) {
      const [cmd, args] = jobCommand(env, kind, repo)
      const program = cmd === 'bash' ? args[0] : cmd
      assert.ok(fs.existsSync(program), program)
      assert.match(path.basename(program), /^factory(\.cmd)?$/)
      assert.deepEqual(args.slice(-1), [command])
    }

    // The engine writes no bytecode, so a repo that does not ignore __pycache__/ stays committed after a factory command.
    git(repo, 'add', 'factory')
    git(repo, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qm', 'factory')
    let l = await live(env, repo)
    if (!l.ok) throw new Error(l.problem)
    assert.deepEqual([l.scheduler, l.automations, l.paused, l.lastTick], ['nhip', [{ id: 'a1', name: 'app · Nhịp', enabled: true }], false, null])
    assert.ok(l.stations.some((s) => s.key === 'build-opus' && s.bot === 'Dinesh'))
    await setPaused(env, repo, true)
    l = await live(env, repo)
    assert.equal(l.ok && l.paused, true)
    await setPaused(env, repo, false)
    l = await live(env, repo)
    assert.equal(l.ok && l.paused, false)
    assert.equal(git(repo, 'status', '--porcelain', '--', 'factory'), '')
    assert.deepEqual(git(repo, 'ls-files', 'factory').split('\n').filter((f) => f.endsWith('.pyc')), [])
    // A reinstall clears bytecode an older engine left anywhere in factory/.
    fs.mkdirSync(path.join(repo, 'factory', 'tests', '__pycache__'), { recursive: true })
    fs.writeFileSync(path.join(repo, 'factory', 'tests', '__pycache__', 'old.cpython-313.pyc'), '')
    assert.equal((await until(env, 'install', repo, 'dev')).code, 0)
    assert.deepEqual(pyc(path.join(repo, 'factory')), [])

    fs.rmSync(path.join(repo, 'factory', '.factory-version'))
    assert.deepEqual((await repoInfo(repo)).installed, { engine: 'its own copy', line: 'dev', managed: false })
    git(repo, 'symbolic-ref', '--delete', 'refs/remotes/origin/HEAD')
    assert.equal((await repoInfo(repo)).base, 'main')
  } finally {
    fs.rmSync(root, { recursive: true, force: true })
  }
})

for (const pc of [true, false]) test(`checks and saves the station table through the engine, ${pc ? 'on the PC' : 'in a project with the old files'}`, async () => {
  const { env, repo, root } = makeMachine()
  try {
    if (!pc) addOldFiles(repo)
    await until(env, 'install', repo, 'dev')
    const folder = pc ? path.join(process.env.FACTORY_HOME!, 'projects', 'app') : path.join(repo, 'factory')
    const now = () => fs.readFileSync(path.join(folder, 'stations.tsv'), 'utf8')
    const table = now()
    const opened = await readFactoryFile(env, repo, 'stations.tsv')
    assert.deepEqual([opened.text, opened.pc], [table, pc])
    const lines = table.split('\n').length
    const broken = table + 'oops\tDinesh\tBuild\n'
    const r = await writeFactoryFile(env, repo, 'stations.tsv', broken)
    assert.equal(r.ok, false)
    assert.match(r.problems.join('\n'), new RegExp(`^line ${lines}: a station row needs at least 6 TAB-separated columns`))
    assert.equal(now(), table)
    assert.equal(fs.existsSync(path.join(folder, 'stations.tsv.tmp')), false)
    const edited = table.replace(/^(build-opus\t[^\t]*\t[^\t]*\t[^\t]*\t[^\t]*\t)[^\t]*/m, '$10 9 * * *')
    assert.deepEqual(await writeFactoryFile(env, repo, 'stations.tsv', edited), { ok: true, problems: [] })
    assert.ok(now().includes('0 9 * * *'))
    // Saves that overlap (a double click, or an edit saved while the last save is checked) never share a temp file.
    const both = await Promise.all([writeFactoryFile(env, repo, 'stations.tsv', table), writeFactoryFile(env, repo, 'stations.tsv', table)])
    assert.deepEqual(both, [{ ok: true, problems: [] }, { ok: true, problems: [] }])
    assert.equal(now(), table)
    const [good, bad] = await Promise.all([writeFactoryFile(env, repo, 'stations.tsv', edited), writeFactoryFile(env, repo, 'stations.tsv', broken)])
    assert.deepEqual([good.ok, bad.ok], [true, false])
    assert.match(bad.problems.join('\n'), /a station row needs at least 6 TAB-separated columns/)
    assert.equal(now(), edited)
    assert.deepEqual(fs.readdirSync(folder).filter((f) => f.startsWith('stations.tsv.tmp')), [])
  } finally {
    fs.rmSync(root, { recursive: true, force: true })
  }
})

test('a project the installer has just set up opens and saves the files on the PC from the start', async () => {
  const { env, repo, root } = makeMachine()
  try {
    await until(env, 'install', repo, 'dev')
    git(repo, 'add', '.')
    git(repo, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qm', 'factory')
    const entry = path.join(process.env.FACTORY_HOME!, 'projects', 'app')
    for (const [name, has] of [['config.sh', /^FACTORY_REPO="acme\/app"$/m], ['stations.tsv', /^build-opus\t/m]] as const) {
      const f = await readFactoryFile(env, repo, name)
      assert.deepEqual([path.resolve(f.file!), f.pc, f.problems], [path.join(entry, name), true, []])
      assert.match(f.text ?? '', has)
      assert.deepEqual(await writeFactoryFile(env, repo, name, f.text + '# mine\n', f.file!), { ok: true, problems: [] })
      assert.equal(fs.readFileSync(path.join(entry, name), 'utf8'), f.text + '# mine\n')
    }
    const saved = fs.readFileSync(path.join(entry, 'config.sh'), 'utf8')
    for (const text of [saved.replace(/^FACTORY_BASE=.*$/m, 'FACTORY_BASE=""'), '# no addresses\n']) {
      const r = await writeFactoryFile(env, repo, 'config.sh', text)
      assert.equal(r.ok, false)
      assert.match(r.problems.join('\n'), /FACTORY_BASE has no value/)
      assert.equal(fs.readFileSync(path.join(entry, 'config.sh'), 'utf8'), saved)
    }
    assert.equal(git(repo, 'status', '--porcelain'), '')
    fs.rmSync(entry, { recursive: true })
    for (const name of ['config.sh', 'stations.tsv'] as const) {
      const f = await readFactoryFile(env, repo, name)
      assert.deepEqual([f.text, f.file], [null, null])
      assert.match(f.problems[0], /^This PC has no settings for this project yet\. Press Update/)
    }
    assert.equal((await until(env, 'install', repo, 'dev')).code, 0)
    assert.equal((await readFactoryFile(env, repo, 'config.sh')).pc, true)
  } finally {
    fs.rmSync(root, { recursive: true, force: true })
  }
})

test('opens and saves the files on the PC once there is an entry, also broken ones, and leaves the checkout alone', async () => {
  const { env, repo, root } = makeMachine()
  try {
    addOldFiles(repo)
    await until(env, 'install', repo, 'dev')
    git(repo, 'add', '.')
    git(repo, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qm', 'factory')
    git(repo, 'update-ref', 'refs/remotes/origin/main', 'HEAD')
    const old = await readFactoryFile(env, repo, 'config.sh')
    assert.deepEqual([old.file, old.pc, old.problems], [path.join(repo, 'factory', 'config.sh'), false, []])
    assert.match(old.text ?? '', /FACTORY_REPO="acme\/app"/)

    assert.deepEqual(await writeFactoryFile(env, repo, 'config.sh', old.text!, old.file!), { ok: true, problems: [] })

    const entry = path.join(process.env.FACTORY_HOME!, 'projects', 'app')
    fs.mkdirSync(entry, { recursive: true })
    fs.writeFileSync(path.join(entry, 'path'), repo + '\n')
    let config = await readFactoryFile(env, repo, 'config.sh')
    assert.deepEqual([config.text, config.pc, path.resolve(config.file!)], ['', true, path.join(entry, 'config.sh')])
    assert.equal((await readFactoryFile(env, repo, 'stations.tsv')).pc, false)
    assert.match((await writeFactoryFile(env, repo, 'config.sh', old.text!, old.file!)).problems[0], /open the tab again/)

    assert.deepEqual(await writeFactoryFile(env, repo, 'config.sh', 'FACTORY_TZ="Asia/Tokyo"', config.file!), { ok: true, problems: [] })
    assert.equal(fs.readFileSync(path.join(entry, 'config.sh'), 'utf8'), 'FACTORY_TZ="Asia/Tokyo"\n')
    const wrong = await writeFactoryFile(env, repo, 'config.sh', 'FACTORY_TZ="Asia/Tokyo"\nFACTORY_WIP_OPUS=two\n')
    assert.deepEqual(wrong, { ok: false, problems: ["line 2: FACTORY_WIP_OPUS must be a number, not 'two'"] })
    assert.match((await writeFactoryFile(env, repo, 'stations.tsv', '# none\n')).problems.join(), /lists no station/)
    assert.deepEqual(fs.readdirSync(entry).sort(), ['config.sh', 'path'])
    assert.equal(fs.readFileSync(path.join(entry, 'config.sh'), 'utf8'), 'FACTORY_TZ="Asia/Tokyo"\n')

    const table = fs.readFileSync(path.join(repo, 'factory', 'stations.tsv'), 'utf8')
    fs.writeFileSync(path.join(entry, 'stations.tsv'), 'short\trow\n')
    fs.writeFileSync(path.join(entry, 'config.sh'), 'FACTORY_WIP_OPUS=two\n')
    config = await readFactoryFile(env, repo, 'config.sh')
    assert.equal(config.text, 'FACTORY_WIP_OPUS=two\n')
    assert.match(config.problems.join('\n'), /config\.sh:1: FACTORY_WIP_OPUS must be a number.*\n.*stations\.tsv:1: a station row needs/)
    const stations = await readFactoryFile(env, repo, 'stations.tsv')
    assert.deepEqual([stations.text, stations.pc], ['short\trow\n', true])
    assert.equal((await writeFactoryFile(env, repo, 'config.sh', 'FACTORY_WIP_OPUS=2\n')).ok, true)
    assert.equal((await writeFactoryFile(env, repo, 'stations.tsv', table)).ok, true)
    assert.deepEqual((await readFactoryFile(env, repo, 'config.sh')).problems, [])
    assert.equal(fs.readFileSync(path.join(entry, 'stations.tsv'), 'utf8'), table)
    assert.equal(git(repo, 'status', '--porcelain'), '')
  } finally {
    fs.rmSync(root, { recursive: true, force: true })
  }
})

test('Go live waits for what origin/main lacks, and the shown command brings it there', async () => {
  const { env, repo: made, root } = makeMachine()
  try {
    const repo = path.join(root, 'my app')
    fs.renameSync(made, repo)
    const origin = path.join(root, 'origin.git')
    git(root, 'init', '-q', '--bare', '-b', 'main', origin)
    for (const [k, v] of [['user.name', 't'], ['user.email', 't@t'], [`url.${origin}.pushInsteadOf`, 'https://github.com/acme/app.git'],
      ['branch.main.remote', 'origin'], ['branch.main.merge', 'refs/heads/main']]) git(repo, 'config', k, v)
    const template = '.github/ISSUE_TEMPLATE/factory.md'
    const commit = (...files: string[]) => (git(repo, 'add', '-f', ...files), git(repo, 'commit', '-qm', 'x'))
    const hold = async () => (await repoInfo(repo)).hold
    const paste = async (shell: string, ...flags: string[]) => execFileSync(shell, [...flags, (await repoInfo(repo)).commitCommand!], { cwd: root, stdio: 'pipe' })
    const write = (f: string, text: string) => (fs.mkdirSync(path.dirname(path.join(repo, f)), { recursive: true }), fs.writeFileSync(path.join(repo, f), text))

    await until(env, 'install', repo, 'dev')
    write('.gitignore', '.github/\n*.env\n')
    commit('factory', '.gitignore')
    git(repo, 'push', '-q')
    git(repo, 'config', 'status.showUntrackedFiles', 'no')
    assert.equal(await hold(), `origin/main does not have .factory/config.sh, ${template}, tools/dev/verify.sh. Write tools/dev/verify.sh first: it is not in the folder either. Commit and push .factory/config.sh, ${template}.`)
    write('tools/dev/verify.sh', 'exit 0\n')
    await paste(findBash(), '-c')
    assert.deepEqual([await hold(), (await repoInfo(repo)).commitCommand], [null, null])
    const onOrigin = () => git(origin, 'ls-tree', '-r', '--name-only', 'main').split('\n')
    for (const f of [template, '.factory/config.sh']) assert.ok(onOrigin().includes(f), f)

    const native = () => (process.platform === 'win32' ? paste('powershell', '-NoProfile', '-Command') : paste('sh', '-c'))
    const rules = 'Changes in .factory/config.sh are not on origin/main. Commit and push .factory/config.sh.'
    write('.factory/project.env', 'FACTORY_PROJECT_NUMBER=1\n')
    write('.factory/secrets.env', 'x\n')
    write('.factory/roles/qa.md', 'x\n')
    assert.equal(await hold(), 'origin/main does not have .factory/project.env, .factory/roles/qa.md. Commit and push .factory/project.env, .factory/roles/qa.md.')
    await native()
    assert.deepEqual(onOrigin().filter((f) => f.startsWith('.factory/')), ['.factory/config.sh', '.factory/project.env', '.factory/roles/qa.md'])
    assert.equal(await hold(), null)
    write('.factory/config.sh', 'FACTORY_RELEASE=""\n')
    assert.equal(await hold(), rules)
    commit('.factory/config.sh')
    assert.equal(await hold(), rules)
    git(repo, 'push', '-q')
    assert.equal(await hold(), null)
    git(repo, 'reset', '-q', '--hard', 'HEAD~1')
    const old = await repoInfo(repo)
    assert.deepEqual([old.hold, old.commitCommand], ['.factory/config.sh changed on origin/main: pull first.', null])
    git(repo, 'merge', '-q', 'origin/main')
    git(repo, 'rm', '-q', '.factory/roles/qa.md')
    git(repo, 'commit', '-qm', 'x')
    git(repo, 'push', '-q')
    git(repo, 'reset', '-q', '--hard', 'HEAD~1')
    assert.equal(await hold(), '.factory/roles/qa.md changed on origin/main: pull first.')
    git(repo, 'merge', '-q', 'origin/main')

    write(template, 'new\n')
    commit(template)
    assert.equal(await hold(), `Changes in ${template} are not on origin/main. Commit and push ${template}.`)
    git(repo, 'push', '-q')
    write('factory/new.md', 'x\n')
    assert.equal(await hold(), 'Changes in factory are not on origin/main. Commit and push factory.')
    await native()
    assert.equal(await hold(), null)

    git(repo, 'rm', '-q', 'tools/dev/verify.sh')
    git(repo, 'commit', '-qm', 'x')
    git(repo, 'push', '-q')
    write('tools/dev/verify.sh', 'exit 0\n')
    commit('tools/dev/verify.sh')
    assert.equal(await hold(), 'origin/main does not have tools/dev/verify.sh. Commit and push tools/dev/verify.sh.')
    git(repo, 'push', '-q')
    write('tools/dev/verify.sh', 'exit 1\n')
    fs.rmSync(path.join(repo, template))
    const info = await repoInfo(repo)
    assert.deepEqual([info.hold, info.missing], [null, ['AGENTS.md', template]])
    git(repo, 'rm', '-q', 'factory/.factory-version')
    git(repo, 'commit', '-qm', 'x')
    git(repo, 'push', '-q')
    assert.equal(await hold(), null)
  } finally {
    fs.rmSync(root, { recursive: true, force: true })
  }
})

test('finds the team in Orca, prompts for the missing bots and writes their souls', async () => {
  const { env, repo, root } = makeMachine()
  try {
    await until(env, 'install', repo, 'dev')
    const l = await live(env, repo)
    const s = botStates(env, l.ok ? l.stations : [])
    assert.equal(s.length, 9)
    const by = Object.fromEntries(s.map((b) => [b.name, b]))
    assert.equal(by.Dinesh.soul, 'other')
    assert.equal(by.Laurie.soul, 'factory')
    assert.equal(by.Monica.home, null)
    assert.ok(by.Dinesh.stations.includes('build-opus'))

    const prompt = botPrompt(env)
    assert.equal(prompt.split('\n').filter((l) => l.includes(' bot create --offer ')).length, 7)
    assert.ok(prompt.includes('--name "Big Head" --purpose "QA: uses the built change'))
    assert.ok(!prompt.includes('"Dinesh"'))

    const d = path.join(env.home, '.orca', 'bots', 'dinesh')
    const first = applySouls(env)
    assert.deepEqual([first.applied, first.kept, first.skipped.length], [['Dinesh'], [path.join(d, 'SOUL.orig.md')], 7])
    assert.equal(fs.readFileSync(path.join(d, 'SOUL.orig.md'), 'utf8'), 'Builds things.\n')
    assert.equal(fs.readFileSync(path.join(d, 'SOUL.md'), 'utf8'), fs.readFileSync(path.join(SRC, 'bots', 'dinesh', 'SOUL.md'), 'utf8'))
    assert.deepEqual(applySouls(env).applied, [])
    // An edit made after the first apply is kept in a backup of its own; the first backup is left as it was.
    fs.writeFileSync(path.join(d, 'SOUL.md'), 'Edited by the owner.\n')
    assert.deepEqual(applySouls(env).kept, [path.join(d, 'SOUL.orig-2.md')])
    assert.equal(fs.readFileSync(path.join(d, 'SOUL.orig-2.md'), 'utf8'), 'Edited by the owner.\n')
    assert.equal(fs.readFileSync(path.join(d, 'SOUL.orig.md'), 'utf8'), 'Builds things.\n')
    // The same text again is not copied a second time.
    fs.writeFileSync(path.join(d, 'SOUL.md'), 'Builds things.\n')
    assert.deepEqual(applySouls(env).kept, [path.join(d, 'SOUL.orig.md')])
    assert.deepEqual(fs.readdirSync(d).filter((f) => f.startsWith('SOUL.orig')).sort(), ['SOUL.orig-2.md', 'SOUL.orig.md'])
    // A soul that is not UTF-8 ("caña" saved as Windows-1252) is backed up byte for byte.
    const cp1252 = Buffer.from([0x63, 0x61, 0xf1, 0x61, 0x0a])
    fs.writeFileSync(path.join(d, 'SOUL.md'), cp1252)
    assert.deepEqual(applySouls(env).kept, [path.join(d, 'SOUL.orig-3.md')])
    assert.ok(fs.readFileSync(path.join(d, 'SOUL.orig-3.md')).equals(cp1252))
    // A SOUL.md that cannot be read is left alone, with no backup.
    fs.rmSync(path.join(d, 'SOUL.md'))
    fs.mkdirSync(path.join(d, 'SOUL.md'))
    const r = applySouls(env)
    assert.deepEqual([r.applied, r.kept, r.unreadable], [[], [], ['Dinesh']])
    assert.ok(fs.statSync(path.join(d, 'SOUL.md')).isDirectory())
  } finally {
    fs.rmSync(root, { recursive: true, force: true })
  }
})

test('reads souls and the engine version the same with CRLF line endings', async () => {
  const { env, repo, root } = makeMachine()
  try {
    const laurie = path.join(env.home, '.orca', 'bots', 'laurie')
    const lf = fs.readFileSync(path.join(SRC, 'bots', 'laurie', 'SOUL.md'), 'utf8').replace(/\r\n/g, '\n')
    for (const text of [lf, lf.replace(/\n/g, '\r\n')]) {
      fs.writeFileSync(path.join(laurie, 'SOUL.md'), text)
      const soul = Object.fromEntries(botStates(env).map((b) => [b.name, b.soul]))
      assert.deepEqual([soul.Laurie, soul.Dinesh], ['factory', 'other'])
      assert.ok(!applySouls(env).applied.includes('Laurie'))
      assert.equal(fs.readFileSync(path.join(laurie, 'SOUL.md'), 'utf8'), text)
      assert.deepEqual(fs.readdirSync(laurie).sort(), ['SOUL.md', 'bot.json'])
      fs.writeFileSync(path.join(env.home, '.orca', 'bots', 'dinesh', 'SOUL.md'), 'Builds things.\n')
    }
    fs.mkdirSync(path.join(repo, 'factory'))
    fs.writeFileSync(path.join(repo, 'factory', '.factory-version'), 'engine 8ffe48a\r\nline dev\r\n')
    assert.deepEqual((await repoInfo(repo)).installed, { engine: '8ffe48a', line: 'dev', managed: true })
  } finally {
    fs.rmSync(root, { recursive: true, force: true })
  }
})

// Orca starts the worker in its own install folder (Orca's src/main/plugins/workers/parent-process/plugin-host-process.ts),
// where Windows finds the app, Orca.exe, before the CLI on PATH (#136).
test('runs the orca CLI on PATH, never an orca.exe in the current folder', { skip: process.platform !== 'win32' }, async () => {
  const root = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), 'bf-')))
  const [app, bin] = [path.join(root, 'app'), path.join(root, 'bin')]
  for (const d of [app, bin]) {
    fs.mkdirSync(d)
    fs.copyFileSync(process.execPath, path.join(d, 'orca.exe'))
  }
  const cwd = process.cwd()
  const names = ['ORCA', 'PATH', 'LOCALAPPDATA', 'NoDefaultCurrentDirectoryInExePath']
  const saved = names.map((n) => process.env[n])
  try {
    process.chdir(app)
    for (const n of names) delete process.env[n]
    process.env.PATH = ['', '.', app, bin].join(path.delimiter)
    assert.equal((await run(defaultEnv().orca, ['-p', 'process.execPath'])).out, path.join(bin, 'orca.exe'))
    process.env.PATH = app
    process.env.LOCALAPPDATA = root
    assert.equal(defaultEnv().orca, path.join(root, 'Programs', 'orca', 'resources', 'bin', 'orca.exe'))
    process.env.ORCA = 'D:\\mine\\orca.exe'
    assert.equal(defaultEnv().orca, 'D:\\mine\\orca.exe')
  } finally {
    process.chdir(cwd)
    names.forEach((n, i) => (saved[i] === undefined ? delete process.env[n] : (process.env[n] = saved[i])))
    fs.rmSync(root, { recursive: true, force: true, maxRetries: 5 })
  }
})

test("says why orca failed in the command's own words", () => {
  const said = (stdout: string, stderr = '') => orcaProblem('orca.exe', { stdout, out: (stdout + stderr).trim() })
  assert.equal(said('{\n  "ok": false,\n  "error": { "code": "x", "message": "Orca is not running" }\n}\n'), 'Orca is not running')
  assert.equal(said('', "node:internal/modules/cjs/loader:1587\r\n  throw err;\r\n  ^\r\n\r\nError: Cannot find module 'C:\\orca\\status'\r\n    at x\r\n"), "Error: Cannot find module 'C:\\orca\\status'")
  assert.equal(said('', 'Access is denied.\r\n'), 'Access is denied.')
  assert.equal(said(''), 'orca.exe did not start or did not answer')
})

test('refuses to hand cmd.exe a word it would expand', () => {
  assert.deepEqual(launch('C:\\f\\factory.cmd', ['status', '--json'], true), ['"C:\\f\\factory.cmd" "status" "--json"', [], { shell: true }])
  for (const [cmd, args] of [['C:\\100%\\factory.cmd', []], ['C:\\f\\factory.cmd', ['C:\\a^b']], ['C:\\f\\factory.cmd', ['say "hi"']]] as const)
    assert.throws(() => launch(cmd, [...args], true), /rename the folder/)
  assert.deepEqual(launch('git', ['%x%'], true), ['git', ['%x%'], {}])
})

// A `factory status --json` answer of schema 1, written here and never produced by this commit's engine: a repository that
// committed a factory/ of schema 1 keeps that engine, so the panel must keep reading this exact text (ADR 0001).
const STATUS_V1 = `{"schema": 1, "line": "dev", "scheduler": "nhip", "automations": [{"name": "app \\u00b7 Nh\\u1ecbp", "id": "a1", "enabled": true}],
  "paused": true, "last_tick": 1797267600, "stations": [{"key": "build-opus", "bot": "Dinesh"}, {"key": "qa", "bot": "Big Head"}]}`

test('reads a schema 1 status answer pinned in this file', () => {
  const stations = [{ key: 'build-opus', bot: 'Dinesh' }, { key: 'qa', bot: 'Big Head' }]
  assert.deepEqual(parseStatus(STATUS_V1), {
    ok: true, scheduler: 'nhip', automations: [{ name: 'app · Nhịp', id: 'a1', enabled: true }], paused: true, lastTick: '2026-12-14 17:00 UTC', stations
  })
  const v1 = JSON.parse(STATUS_V1)
  assert.deepEqual(parseStatus(JSON.stringify({ ...v1, automations: null, last_tick: null, added: 'later' })), {
    ok: true, scheduler: 'nhip', automations: null, paused: true, lastTick: null, stations
  })
  assert.deepEqual(parseStatus(JSON.stringify({ ...v1, schema: 2 })), { ok: false, problem: 'factory/ is newer than this panel: update the plugin.' })
  for (const wrong of ['null', '[]', JSON.stringify({ ...v1, last_tick: 1e17 }), JSON.stringify({ ...v1, last_tick: 'soon' }),
    JSON.stringify({ ...v1, stations: [{ key: 'qa' }] }), JSON.stringify({ ...v1, automations: [{ name: 'x' }] }), JSON.stringify({ ...v1, paused: 'no' })])
    assert.match((parseStatus(wrong) as { problem: string }).problem, /^factory status printed an answer this panel cannot read: /, wrong)
  assert.match((parseStatus('Traceback') as { problem: string }).problem, /^factory status printed no JSON: Traceback/)
})

test('reads a schema 1 settings answer pinned in this file', () => {
  const v1 = { schema: 1, files: { pc: null, project: ['factory/config.sh'], stations: 'C:/r/factory/stations.tsv' },
    problems: [{ file: 'factory/config.sh', line: 3, problem: 'is wrong', on: 'origin/main' }, { file: null, line: null, problem: 'two entries' }] }
  const place = (change: object, name: 'config.sh' | 'stations.tsv' = 'config.sh') => parsePlace(JSON.stringify({ ...v1, ...change }), '/r', name)
  const problems = ['origin/main factory/config.sh:3: is wrong', 'two entries']
  assert.deepEqual(place({}), { file: path.join('/r', 'factory', 'config.sh'), pc: false, problems })
  assert.deepEqual(place({}, 'stations.tsv'), { file: 'C:/r/factory/stations.tsv', pc: false, problems })
  const why = (p: ReturnType<typeof place>) => ('problem' in p ? p.problem : '')
  assert.match(why(place({ files: { ...v1.files, project: ['.factory/config.sh'] } })), /^This PC has no settings of its own/)
  assert.equal(why(place({ schema: 2 })), 'factory/ is newer than this panel: update the plugin.')
  for (const wrong of [{ files: null }, { files: { ...v1.files, pc: 1 } }, { problems: null }]) assert.match(why(place(wrong)), /^factory settings printed an answer this panel cannot read/)
  assert.match(why(parsePlace('Traceback', '/r', 'config.sh')), /^factory settings printed no JSON: Traceback/)
})

test('the plugin reaches engine state only through factory commands (ADR 0001)', () => {
  const dir = path.join(SRC, 'plugin')
  const shipped = fs.readdirSync(dir).filter((f) => /\.tsx?$/.test(f) && !/\.(test|check)\.tsx?$/.test(f) && f !== 'fixture.ts')
  assert.ok(shipped.includes('core.ts') && shipped.includes('panel.tsx'))
  for (const f of shipped) {
    const hit = /nhip|nhịp|git-common-dir/i.exec(fs.readFileSync(path.join(dir, f), 'utf8'))
    assert.equal(hit, null, `${f} names engine state (${hit?.[0]}): ask the engine through a factory command instead`)
  }
})
