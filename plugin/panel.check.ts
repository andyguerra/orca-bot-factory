// What `orca plugin check` renders: the panel with no repository yet, and for an installed repo
// whose factory/ is not pushed yet, with stand-in worker answers.
import { defineCheck } from 'orca/testing'

const team = ['Monica', 'Richard', 'Gavin', 'Erlich', 'Dinesh', 'Gilfoyle', 'Big Head', 'Laurie', 'Jared']
const bots = team.map((name, i) => ({
  name, folder: name.toLowerCase(), role: name, purpose: 'p', home: i % 3 ? `/h/${name}` : null,
  soul: (i % 3 ? (i % 2 ? 'factory' : 'other') : 'none') as 'factory' | 'other' | 'none', stations: i === 4 ? ['build-opus', 'build-sonnet'] : []
}))
const checks = [
  { id: 'gh', label: 'GitHub CLI', ok: true, detail: 'gh version 2.63.0' },
  { id: 'gh-auth', label: 'GitHub sign-in', ok: true, detail: 'signed in' },
  { id: 'jq', label: 'jq', ok: true, detail: 'jq-1.7.1' },
  { id: 'codex', label: 'Codex', ok: false, detail: 'not found (remove codex: models from stations.tsv)', optional: true }
]
const repo = { path: '/Users/you/code/app', ok: true, name: 'app', slug: 'you/app', base: 'main', installed: { engine: 'e83a181', line: 'dev', managed: true }, missing: ['tools/dev/verify.sh'], hold: 'origin/main does not have factory, tools/dev/verify.sh. Write tools/dev/verify.sh first: it is not in the folder either. Commit and push factory.', commitCommand: 'git -C "/Users/you/code/app" add factory\ngit -C "/Users/you/code/app" commit -m "Add the bot factory"\ngit -C "/Users/you/code/app" push' }

export default defineCheck({
  empty: {
    requests: {
      'repos.list': () => ({ repos: [{ name: 'app', path: repo.path }] }),
      'checks.get': () => ({ checks }),
      'overview.get': () => ({ repo: null, lines: ['dev'], bots, live: null, jobs: [] })
    }
  },
  installed: {
    storage: {},
    requests: {
      'repos.list': () => ({ repos: [{ name: 'app', path: repo.path }] }),
      'checks.get': () => ({ checks }),
      'overview.get': () => ({ repo, lines: ['dev'], bots, live: { ok: true, scheduler: 'default', automations: [], paused: false, lastTick: null, stations: [] }, jobs: [] }),
      'file.get': () => ({ text: 'FACTORY_REPO="you/app"\nFACTORY_TZ="Asia/Ho_Chi_Minh"\nFACTORY_CHAT_LANGUAGE="English"\n', file: '/Users/you/code/app/factory/config.sh', pc: false, problems: [] })
    }
  }
})
