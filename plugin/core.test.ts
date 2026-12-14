// The panel's steps on the made-up machine of fixture.ts.
import * as fs from 'node:fs'
import * as path from 'node:path'
import { assert, test } from 'orca/testing'
import {
  applySouls, botPrompt, botStates, jobCommand, launch, live, readFactoryFile, repoInfo, setPaused, startJob, writeFactoryFile,
  type Env, type Job
} from './core'
import { git, makeMachine, SRC } from './fixture'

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

    const job = await until(env, 'install', repo, 'dev')
    assert.equal(job.code, 0, job.out)
    info = await repoInfo(repo)
    assert.equal(info.installed?.line, 'dev')
    assert.deepEqual(info.missing, ['tools/dev/verify.sh', 'AGENTS.md', '.github/ISSUE_TEMPLATE/factory.md'])
    assert.equal(info.uncommitted, true)
    assert.equal(info.notPushed, true)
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
    assert.equal((await repoInfo(repo)).uncommitted, false)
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

test('checks and saves the station table through the engine', async () => {
  const { env, repo, root } = makeMachine()
  try {
    await until(env, 'install', repo, 'dev')
    const table = readFactoryFile(repo, 'stations.tsv')!
    const lines = table.split('\n').length
    const broken = table + 'oops\tDinesh\tBuild\n'
    const r = await writeFactoryFile(env, repo, 'stations.tsv', broken)
    assert.equal(r.ok, false)
    assert.match(r.problems.join('\n'), new RegExp(`^line ${lines}: a station row needs at least 6 TAB-separated columns`))
    assert.equal(readFactoryFile(repo, 'stations.tsv'), table)
    assert.equal(fs.existsSync(path.join(repo, 'factory', 'stations.tsv.tmp')), false)
    const edited = table.replace(/^(build-opus\t[^\t]*\t[^\t]*\t[^\t]*\t[^\t]*\t)[^\t]*/m, '$10 9 * * *')
    assert.deepEqual(await writeFactoryFile(env, repo, 'stations.tsv', edited), { ok: true, problems: [] })
    assert.ok(readFactoryFile(repo, 'stations.tsv')!.includes('0 9 * * *'))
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
  } finally {
    fs.rmSync(root, { recursive: true, force: true })
  }
})

test('refuses to hand cmd.exe a word it would expand', () => {
  assert.deepEqual(launch('C:\\f\\factory.cmd', ['status', '--json'], true), ['"C:\\f\\factory.cmd" "status" "--json"', [], { shell: true }])
  for (const [cmd, args] of [['C:\\100%\\factory.cmd', []], ['C:\\f\\factory.cmd', ['C:\\a^b']], ['C:\\f\\factory.cmd', ['say "hi"']]] as const)
    assert.throws(() => launch(cmd, [...args], true), /rename the folder/)
  assert.deepEqual(launch('git', ['%x%'], true), ['git', ['%x%'], {}])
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
