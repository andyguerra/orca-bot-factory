// The panel's steps on the made-up machine of fixture.ts.
import * as fs from 'node:fs'
import * as path from 'node:path'
import { assert, test } from 'orca/testing'
import {
  applySouls, botPrompt, botStates, jobCommand, live, readFactoryFile, repoInfo, setPaused, startJob, stationProblems, writeFactoryFile,
  type Env, type Job
} from './core'
import { git, makeMachine, SRC } from './fixture'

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
    fs.rmSync(path.join(repo, 'factory', '.factory-version'))
    assert.deepEqual((await repoInfo(repo)).installed, { engine: 'its own copy', line: 'dev', managed: false })
    git(repo, 'symbolic-ref', '--delete', 'refs/remotes/origin/HEAD')
    assert.equal((await repoInfo(repo)).base, 'main')
  } finally {
    fs.rmSync(root, { recursive: true, force: true })
  }
})

test('checks and saves the station table', async () => {
  const { env, repo, root } = makeMachine()
  try {
    await until(env, 'install', repo, 'dev')
    const table = readFactoryFile(repo, 'stations.tsv')!
    assert.deepEqual(stationProblems(table, repo), [])
    const broken = table + 'oops\tDinesh\tBuild\n'
    assert.ok(stationProblems(broken)[0].includes('3 columns'))
    assert.deepEqual(writeFactoryFile(repo, 'stations.tsv', broken).ok, false)
    assert.equal(readFactoryFile(repo, 'stations.tsv'), table)
    const edited = table.replace(/^(build-opus\t[^\t]*\t[^\t]*\t[^\t]*\t[^\t]*\t)[^\t]*/m, '$10 9 * * *')
    assert.deepEqual(writeFactoryFile(repo, 'stations.tsv', edited), { ok: true, problems: [] })
    assert.ok(readFactoryFile(repo, 'stations.tsv')!.includes('0 9 * * *'))
  } finally {
    fs.rmSync(root, { recursive: true, force: true })
  }
})

test('finds the team in Orca, prompts for the missing bots and writes their souls', async () => {
  const { env, repo, root } = makeMachine()
  try {
    await until(env, 'install', repo, 'dev')
    const s = botStates(env, repo)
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

    assert.deepEqual(applySouls(env).applied, ['Dinesh'])
    const d = path.join(env.home, '.orca', 'bots', 'dinesh')
    assert.equal(fs.readFileSync(path.join(d, 'SOUL.orig.md'), 'utf8'), 'Builds things.\n')
    assert.equal(fs.readFileSync(path.join(d, 'SOUL.md'), 'utf8'), fs.readFileSync(path.join(SRC, 'bots', 'dinesh', 'SOUL.md'), 'utf8'))
    assert.deepEqual(applySouls(env).applied, [])
  } finally {
    fs.rmSync(root, { recursive: true, force: true })
  }
})

test('reads the scheduler and pauses it', async () => {
  const { env, repo, root } = makeMachine()
  try {
    let l = await live(env, repo)
    assert.deepEqual([l.automation, l.enabled, l.paused], ['a1', true, false])
    await setPaused(repo, true)
    assert.equal((await live(env, repo)).paused, true)
    await setPaused(repo, false)
    l = await live(env, repo)
    assert.equal(l.paused, false)
  } finally {
    fs.rmSync(root, { recursive: true, force: true })
  }
})
