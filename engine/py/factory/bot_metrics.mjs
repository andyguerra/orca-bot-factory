// Refreshes Bot Metrics' numbers outside Orca: `node bot_metrics.mjs <the plugin's main file>` (started by bot_metrics.py).
// It loads the installed plugin's worker as Orca does and asks it for a view with a fresh scan, as its panel does; the
// worker writes summary.json when the scan ends. What the worker keeps in Orca (its budget, its notes) reads as empty here
// and nothing it saves or shows goes anywhere, so a refresh changes no setting and raises no notification.
import * as nodeModule from 'node:module'
import { existsSync } from 'node:fs'
import { fileURLToPath, pathToFileURL } from 'node:url'

async function refresh(main) {
  if (!process.features.typescript || !nodeModule.registerHooks)
    throw new Error(`Node ${process.version} cannot run the plugin's TypeScript; it needs 22.18, 23.6 or later`)
  // Orca resolves ./util, ./util.js and ./util.ts to util.ts, and ./store to store/index.ts (docs/reference/plugin-authoring.md
  // in github.com/stablyai/orca); Node alone wants the exact file name.
  nodeModule.registerHooks({
    resolve(specifier, context, next) {
      if (/^\.\.?\//.test(specifier))
        for (const name of [`${specifier}.ts`, specifier.replace(/\.js$/, '.ts'), `${specifier}/index.ts`]) {
          const url = new URL(name, context.parentURL)
          if (existsSync(fileURLToPath(url))) return next(url.href, context)
        }
      return next(specifier, context)
    }
  })
  const views = {}
  const worker = await import(pathToFileURL(main).href)
  await worker.default({
    storage: { get: async () => null, set: async () => {} },
    host: { call: async () => null },
    commands: { register() {} },
    panels: { handle: (name, answer) => { views[name] = answer } },
    log() {}
  })
  // canvas.get answers only when the scan has ended; metrics.get answers after 1.5 seconds with what is read so far.
  if (!views['canvas.get']) throw new Error('the plugin no longer has the canvas.get view this command refreshes with')
  await views['canvas.get']({ hours: 24, refresh: true })
}

try {
  await refresh(process.argv[2])
  process.exit(0)
} catch (e) {
  console.error(e instanceof Error ? e.message : String(e))
  process.exit(1)
}
