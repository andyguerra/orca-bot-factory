// A made-up machine for the tests: a throwaway repo with a GitHub-looking origin, a home with Orca
// bots, and a fake orca CLI. Nothing here reaches GitHub or the real Orca.
import { execFileSync } from 'node:child_process'
import * as fs from 'node:fs'
import * as os from 'node:os'
import * as path from 'node:path'
import { fileURLToPath } from 'node:url'
import type { Env } from './core'

export const SRC = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
export const git = (cwd: string, ...a: string[]) => execFileSync('git', a, { cwd, stdio: 'pipe' }).toString().trim()

/** What an install from before .factory/ left in a project. Run it before the installer, which then only updates the program. */
export const addOldFiles = (repo: string) => {
  const factory = path.join(repo, 'factory')
  fs.mkdirSync(factory)
  fs.copyFileSync(path.join(SRC, 'lines', 'dev', 'stations.tsv'), path.join(factory, 'stations.tsv'))
  const addresses = { REPO: 'acme/app', OWNER: 'acme', BASE: 'main', MAIN_CHECKOUT: repo.replace(/\\/g, '/') }
  let config = fs.readFileSync(path.join(SRC, 'lines', 'dev', 'config.sh'), 'utf8')
  for (const [name, value] of Object.entries(addresses)) config = config.replace(`\nFACTORY_${name}=""`, `\nFACTORY_${name}="${value}"`)
  fs.writeFileSync(path.join(factory, 'config.sh'), config)
  fs.writeFileSync(path.join(factory, '.factory-version'), 'engine old\nline dev\n')
}

export function makeMachine(): { env: Env; repo: string; root: string } {
  const root = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), 'bf-')))
  const repo = path.join(root, 'app')
  fs.mkdirSync(repo)
  git(repo, 'init', '-q', '-b', 'main')
  git(repo, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '--allow-empty', '-m', 'first')
  git(repo, 'remote', 'add', 'origin', 'https://github.com/acme/app.git')
  git(repo, 'update-ref', 'refs/remotes/origin/main', 'HEAD')
  git(repo, 'symbolic-ref', 'refs/remotes/origin/HEAD', 'refs/remotes/origin/main')
  const home = path.join(root, 'home')
  process.env.FACTORY_HOME = path.join(root, 'factory-home') // no test reads the owner's settings
  const bot = (folder: string, name: string, soul: string) => {
    fs.mkdirSync(path.join(home, '.orca', 'bots', folder), { recursive: true })
    fs.writeFileSync(path.join(home, '.orca', 'bots', folder, 'bot.json'), JSON.stringify({ id: folder, name, agent: 'claude' }))
    fs.writeFileSync(path.join(home, '.orca', 'bots', folder, 'SOUL.md'), soul)
  }
  bot('dinesh', 'Dinesh', 'Builds things.\n')
  bot('laurie', 'Laurie', fs.readFileSync(path.join(SRC, 'bots', 'laurie', 'SOUL.md'), 'utf8'))
  bot('helper', 'Helper', 'Not a factory bot.\n')
  // The fake orca is a Node script behind a launcher: an orca.exe on Windows, a shell script elsewhere.
  const fake = path.join(root, 'orca.js')
  fs.writeFileSync(fake, `const a = process.argv.slice(2)
if (a[0] === 'automations' && a[1] === 'list') console.log(JSON.stringify({ id: '1', ok: true, result: { automations: [{ id: 'a1', name: 'app · Nhịp', enabled: true }] } }))
else console.log('fake orca ' + a.join(' '))
`)
  const windows = process.platform === 'win32'
  const orca = windows
    ? execFileSync('py', ['-3', '-I', path.join(SRC, 'engine', 'tests', 'windows_exe.py'), path.join(root, 'orca'), 'orca', process.execPath, fake]).toString().trim()
    : path.join(root, 'orca')
  if (!windows) fs.writeFileSync(orca, `#!/bin/sh\nexec "${process.execPath}" "${fake}" "$@"\n`, { mode: 0o755 })
  return { env: { home, orca, src: SRC }, repo, root }
}
