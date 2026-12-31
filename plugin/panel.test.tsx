// The panel over stand-in worker answers: the six steps, the bot prompt, and Go live held back.
import { assert, mockHost, mount, test } from 'orca/testing'
import * as panel from './panel'

const bots = ['Monica', 'Dinesh'].map((name, i) => ({
  name, folder: name.toLowerCase(), role: i ? 'Builder' : 'Navigator', purpose: 'p', home: i ? '/h/dinesh' : null, soul: (i ? 'other' : 'none') as 'other' | 'none', stations: i ? ['build-opus'] : []
}))

test('walks the steps for an installed, unpushed repo', async () => {
  const host = mockHost({
    storage: {},
    requests: {
      'repos.list': () => ({ repos: [{ name: 'app', path: '/r/app' }] }),
      'checks.get': () => ({ checks: [{ id: 'gh', label: 'GitHub CLI', ok: true, detail: 'gh 2.63' }, { id: 'jq', label: 'jq', ok: false, detail: 'not found', fix: 'brew install jq' }] }),
      'overview.get': ({ repo }) => ({
        repo: repo ? { path: repo, ok: true, name: 'app', slug: 'acme/app', base: 'main', installed: { engine: 'abc', line: 'dev', managed: true }, missing: ['AGENTS.md'], hold: 'origin/main does not have factory. Commit and push factory.', commitCommand: 'git -C "/r/app" add factory' } : null,
        lines: ['dev'],
        bots,
        live: repo ? { ok: true as const, scheduler: 'default', automations: [], paused: false, lastTick: null, stations: [] } : null,
        jobs: []
      }),
      'file.get': ({ name }) => name === 'config.sh'
        ? { text: 'FACTORY_TZ="UTC"\n', file: '/h/projects/app/config.sh', pc: true, problems: ['/h/projects/app/config.sh:1: is wrong'] }
        : { text: 'build-opus\n', file: '/r/app/factory/stations.tsv', pc: false, problems: [] },
      'file.save': () => ({ ok: false, problems: ['line 1: a row is too short'] }),
      'bots.prompt': () => ({ prompt: 'orca bot create --offer --name "Monica"' })
    }
  })
  const view = await mount(panel, { host })
  await view.select({ label: 'Repository' }, '/r/app')
  const s = view.summary().join('\n')
  for (const t of ['1. This machine', '2. Install into the repository', '3. Configure and test', '4. The bot team', '5. GitHub labels and board', '6. Go live'])
    assert.ok(s.includes(t), `${t} missing from:\n${s}`)
  assert.equal(view.valueOf({ label: 'config.sh contents' }), 'FACTORY_TZ="UTC"\n')
  await view.press({ text: 'Show the prompt' })
  assert.ok(view.find({ text: /bot create --offer/ }))
  assert.ok(view.find({ text: /origin\/main does not have factory\./ }))
  assert.ok(view.find({ text: /git -C "\/r\/app" add factory/ }))
  for (const t of [/^\/h\/projects\/app\/config\.sh \(on this PC/, /rules are in \.factory\//, /config\.sh:1: is wrong/]) assert.ok(view.find({ text: t }), String(t))
  await view.select({ label: 'File' }, 'stations.tsv')
  assert.ok(view.find({ text: '/r/app/factory/stations.tsv' }))
  assert.equal(view.find({ text: /on this PC|rules are in|is wrong/ }), null)
  await view.type({ label: 'stations.tsv contents' }, 'short\n')
  await view.press({ text: 'Save' })
  assert.ok(view.find({ text: /line 1: a row is too short/ }))
  assert.deepEqual(view.errors, [])
  assert.deepEqual(view.refusals, [])
  await view.unmount()
})
