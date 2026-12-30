// The worker over a mock Orca host, on the made-up machine of fixture.ts.
import * as fs from 'node:fs'
import * as path from 'node:path'
import { assert, mockHost, mountWorker, test } from 'orca/testing'
import { makeMachine } from './fixture'
import type { Job } from './core'
import { activateWith } from './worker'

test('lists repos, installs, refuses a second step at once, and holds Go live until factory/ is pushed', async () => {
  const { env, repo, root } = makeMachine()
  const host = mockHost({ results: { 'project.list': { projects: [{ id: 'p', name: 'app', kind: 'git', hostId: null, path: repo }, { id: 'f', name: 'notes', kind: 'folder', hostId: null, path: '/x' }, { id: 'l', name: 'web', kind: 'git', hostId: 'local', path: '/w' }, { id: 'r', name: 'far', kind: 'git', hostId: 'ssh-box', path: '/f' }], truncated: false } } })
  const worker = await mountWorker({ default: (orca) => activateWith(orca, env) }, { host })
  try {
    assert.deepEqual(await worker.request('repos.list'), { repos: [{ name: 'app', path: repo }, { name: 'web', path: '/w' }] })
    const before = (await worker.request('overview.get', { repo })) as { repo: { installed: unknown }; lines: string[]; live: unknown }
    assert.deepEqual([before.repo.installed, before.lines.includes('dev'), before.live], [null, true, null])

    const tests = worker.request('job.start', { repo, kind: 'tests' })
    await assert.rejects(tests, /install the factory first/)
    const job = (await worker.request('job.start', { repo, kind: 'install', line: 'dev' })) as Job
    await assert.rejects(worker.request('job.start', { repo, kind: 'install' }), /still running/)
    for (let i = 0; i < 3000 && !worker.posts.some((p) => (p.payload as Job).id === job.id && (p.payload as Job).done); i++) await new Promise((r) => setTimeout(r, 100))
    const done = worker.posts.map((p) => p.payload as Job).find((j) => j.id === job.id && j.done)!
    assert.equal(done.code, 0)

    await assert.rejects(worker.request('job.start', { repo, kind: 'golive' }), /origin\/main does not have factory, .*tools\/dev\/verify\.sh/)
    fs.rmSync(`${repo}/factory/.factory-version`)
    await assert.rejects(worker.request('job.start', { repo, kind: 'install' }), /not installed by Bot Factory/)
    await assert.rejects(worker.request('file.get', { repo, name: '../.ssh/id_rsa' as 'config.sh' }), /not an editable file/)
    await assert.rejects(worker.request('file.save', { repo, name: `${repo}/factory/config.sh` as 'config.sh', text: '' }), /not an editable file/)
    const f = (await worker.request('file.get', { repo, name: 'config.sh' })) as { text: string }
    assert.ok(f.text.includes('FACTORY_REPO="acme/app"'))
    // The PC gets its entry while the panel still holds the old file's text: that text is not saved over it.
    const entry = path.join(process.env.FACTORY_HOME!, 'projects', 'app')
    fs.mkdirSync(entry, { recursive: true })
    fs.writeFileSync(path.join(entry, 'path'), repo)
    const save = (text: string) => worker.request('file.save', { repo, name: 'config.sh', text }) as Promise<{ ok: boolean; problems: string[] }>
    assert.match((await save(f.text)).problems.join(), /open the tab again/)
    await worker.request('file.get', { repo, name: 'config.sh' })
    assert.equal((await save('FACTORY_WIP_OPUS=2\n')).ok, true)
    assert.equal(fs.readFileSync(path.join(entry, 'config.sh'), 'utf8'), 'FACTORY_WIP_OPUS=2\n')
    const after = (await worker.request('overview.get', { repo })) as { live: { automations: { id: string }[] }; bots: { name: string; stations: string[] }[] }
    assert.equal(after.live.automations[0].id, 'a1')
    assert.ok(after.bots.find((b) => b.name === 'Dinesh')!.stations.includes('build-opus'))
    // An engine from before `factory status`: the scheduler step says so instead of failing.
    const cli = `${repo}/factory/py/factory/cli.py`
    fs.writeFileSync(cli, fs.readFileSync(cli, 'utf8').replace('"status": _status, ', ''))
    const old = (await worker.request('overview.get', { repo })) as { live: { ok: boolean; problem: string } }
    assert.deepEqual(old.live, { ok: false, problem: 'factory/ is older than this panel: update factory/ by hand.' })
    fs.writeFileSync(cli, fs.readFileSync(cli, 'utf8').replace('"settings": _settings, ', ''))
    assert.deepEqual(await worker.request('file.get', { repo, name: 'config.sh' }), { text: null, file: null, pc: false, problems: [old.live.problem] })
    assert.deepEqual(worker.refusals, [])
  } finally {
    await worker.deactivate()
    fs.rmSync(root, { recursive: true, force: true })
  }
})
