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
  const bot = (folder: string, name: string, soul: string) => {
    fs.mkdirSync(path.join(home, '.orca', 'bots', folder), { recursive: true })
    fs.writeFileSync(path.join(home, '.orca', 'bots', folder, 'bot.json'), JSON.stringify({ id: folder, name, agent: 'claude' }))
    fs.writeFileSync(path.join(home, '.orca', 'bots', folder, 'SOUL.md'), soul)
  }
  bot('dinesh', 'Dinesh', 'Builds things.\n')
  bot('laurie', 'Laurie', fs.readFileSync(path.join(SRC, 'bots', 'laurie', 'SOUL.md'), 'utf8'))
  bot('helper', 'Helper', 'Not a factory bot.\n')
  const orca = path.join(root, 'orca')
  fs.writeFileSync(orca, `#!/bin/sh\ncase "$1 $2" in\n"automations list") echo '{"id":"1","ok":true,"result":{"automations":[{"id":"a1","name":"app · Nhịp","enabled":true}]}}' ;;\n*) echo "fake orca $*" ;;\nesac\n`)
  fs.chmodSync(orca, 0o755)
  return { env: { home, orca, src: SRC }, repo, root }
}
