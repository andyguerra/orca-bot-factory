// The Bot Factory panel: six steps from an empty repository to a running bot team.
// No build step: Orca strips the types and compiles the JSX when the panel loads.
import {
  atom, Badge, Button, Callout, Card, CodeView, Heading, KeyValue, plugin, read, Row, Select, set, Stack, Tab, Table, Tabs,
  Text, Textarea, type PanelContext
} from 'orca'
import type { BotState, Check, Editable, Job, JobKind, OpenFile } from './core'
import type { Overview } from './protocol'

const repo = atom('repo', '', { persist: 'plugin' })
const line = atom('line', 'dev', { persist: 'plugin' })
const repos = atom<{ name: string; path: string }[]>([])
const view = atom<Overview | null>(null)
const machine = atom<Check[] | null>(null)
const tab = atom<Editable>('config.sh')
const text = atom<string | null>(null)
const open = atom<OpenFile | null>(null)
const dirty = atom(false)
const problems = atom<string[]>([])
const saved = atom('')
const prompt = atom('')
const souls = atom('')
const error = atom('')
const busy = atom(false)
const saving = atom(false)

async function call<T>(f: () => Promise<T>): Promise<T | null> {
  set(error, '')
  try {
    return await f()
  } catch (e) {
    set(error, e instanceof Error ? e.message : String(e))
    return null
  }
}

async function refresh(): Promise<void> {
  const r = read(repo)
  const o = await call(() => plugin.request('overview.get', { repo: r }))
  if (o) set(view, o)
}

async function loadFile(name: Editable): Promise<void> {
  set(tab, name)
  set(problems, [])
  set(saved, '')
  set(text, null) // the last tab's text must not stand under this one while the engine looks the file up
  set(open, null)
  set(dirty, false)
  const r = read(repo)
  if (!r || !read(view)?.repo?.installed) return
  const f = await call(() => plugin.request('file.get', { repo: r, name }))
  if (read(repo) !== r || read(tab) !== name) return
  set(open, f)
  set(text, f?.text ?? null)
}

async function choose(path: string): Promise<void> {
  set(repo, path)
  set(prompt, '')
  set(souls, '')
  await refresh()
  await loadFile(read(tab))
}

async function start(kind: JobKind): Promise<void> {
  set(busy, true)
  await call(() => plugin.request('job.start', { repo: read(repo), kind, line: read(line) }))
  set(busy, false)
  await refresh()
}

async function save(): Promise<void> {
  set(saving, true)
  const [at, name, t] = [read(repo), read(tab), read(text) ?? '']
  const here = () => read(repo) === at && read(tab) === name
  const r = await call(() => plugin.request('file.save', { repo: at, name, text: t }))
  set(saving, false)
  if (!r) return
  if (!here()) return r.ok ? undefined : set(error, `${name} was not saved: ${r.problems.join('\n')}`)
  set(problems, r.problems)
  if (!r.ok) return
  set(dirty, read(text) !== t)
  set(saved, `Saved ${name}.`)
  const f = await call(() => plugin.request('file.get', { repo: at, name })) // what is broken may be repaired now
  if (f && here()) set(open, f)
}

export function setup(ctx: PanelContext): void {
  ctx.subscriptions.push(
    plugin.on('job.changed', (j) => {
      const v = read(view)
      if (!v || j.repo !== read(repo)) return
      set(view, { ...v, jobs: [...v.jobs.filter((x) => x.id !== j.id), j] })
      if (j.done) void refresh().then(() => (j.kind === 'install' ? loadFile(read(tab)) : undefined))
    })
  )
  void plugin.request('repos.list').then((r) => set(repos, r.repos))
  void plugin.request('checks.get').then((r) => set(machine, r.checks))
  void refresh().then(() => loadFile(read(tab)))
}

function lastJob(kind: JobKind): Job | undefined {
  return read(view)?.jobs.filter((j) => j.kind === kind).slice(-1)[0]
}

function JobOut({ kind }: { kind: JobKind }) {
  const j = lastJob(kind)
  if (!j) return null
  return (
    <Stack gap="xs">
      <Row gap="xs">
        <Badge tone={!j.done ? 'accent' : j.code === 0 ? 'success' : 'danger'}>{!j.done ? 'running' : j.code === 0 ? 'done' : `failed (${j.code})`}</Badge>
      </Row>
      <CodeView code={j.out} language="shell" maxHeight="sm" wrap label={`${kind} output`} />
    </Stack>
  )
}

function Step({ n, title, state, children }: { n: number; title: string; state: 'done' | 'todo' | 'blocked' | 'warn'; children?: unknown }) {
  const tone = state === 'done' ? 'success' : state === 'warn' ? 'warning' : state === 'blocked' ? 'neutral' : 'accent'
  const word = state === 'done' ? 'done' : state === 'warn' ? 'check' : state === 'blocked' ? 'waiting' : 'to do'
  return (
    <Card>
      <Stack gap="sm">
        <Row justify="between">
          <Heading level={3}>{`${n}. ${title}`}</Heading>
          <Badge tone={tone}>{word}</Badge>
        </Row>
        {children as never}
      </Stack>
    </Card>
  )
}

function Machine() {
  const list = read(machine)
  const need = list?.filter((c) => !c.ok && !c.optional) ?? []
  return (
    <Step n={1} title="This machine" state={!list ? 'todo' : need.length ? 'warn' : 'done'}>
      {list ? (
        <KeyValue items={list.map((c) => ({ label: c.label + (c.optional ? ' (optional)' : ''), value: c.ok ? c.detail : `${c.detail}${c.fix ? ' — ' + c.fix : ''}`, tone: c.ok ? 'success' : c.optional ? 'neutral' : 'danger' }))} />
      ) : (
        <Text muted>Checking…</Text>
      )}
      <Row>
        <Button variant="ghost" size="sm" icon="refresh" onPress={() => plugin.request('checks.get').then((r) => set(machine, r.checks))}>Check again</Button>
      </Row>
    </Step>
  )
}

function Install() {
  const v = read(view)
  const info = v?.repo
  const ready = Boolean(info?.ok)
  return (
    <Step n={2} title="Install into the repository" state={!ready ? 'blocked' : info?.installed ? (info.missing.length ? 'warn' : 'done') : 'todo'}>
      {info?.problem ? <Callout tone="warning">{info.problem}</Callout> : null}
      {info?.ok ? (
        <KeyValue items={[
          { label: 'GitHub', value: info.slug, code: true },
          { label: 'Base branch', value: info.base ?? 'unknown (no origin/HEAD)' },
          { label: 'Factory', value: info.installed ? (info.installed.managed ? `engine ${info.installed.engine}, line ${info.installed.line}` : `its own factory/ (line ${info.installed.line})`) : 'not installed', tone: info.installed ? 'success' : 'neutral' }
        ]} />
      ) : null}
      {info?.installed && !info.installed.managed ? (
        <Callout tone="neutral" title="Kept as it is">This repository has its own factory/, not one Bot Factory installed, so the panel never overwrites it. The other steps still work.</Callout>
      ) : null}
      {info?.missing.length ? (
        <Callout tone="warning" title="The dev line also needs">
          {info.missing.join(', ')}: a build-and-test script the gate runs, the notes every bot reads first, and the issue template.
        </Callout>
      ) : null}
      <Row gap="sm" align="end">
        <Select label="Line" value={read(line)} options={(v?.lines ?? ['dev']).map((l) => ({ value: l, label: l }))} onChange={(x) => set(line, x)} />
        <Button icon="download" disabled={!ready || read(busy) || (info?.installed ? !info.installed.managed : false)} onPress={() => start('install')}>{info?.installed ? 'Update' : 'Install'}</Button>
      </Row>
      <Text muted size="xs">Copies the engine and the line into factory/. Your config.sh and edited line files are kept on update.</Text>
      <JobOut kind="install" />
    </Step>
  )
}

function Configure() {
  const v = read(view)
  const installed = Boolean(v?.repo?.installed)
  const t = read(text)
  const f = read(open)
  const tests = lastJob('tests')
  return (
    <Step n={3} title="Configure and test" state={!installed ? 'blocked' : tests?.done && tests.code === 0 ? 'done' : 'todo'}>
      {installed ? (
        <Stack gap="sm">
          <Tabs label="File" value={read(tab)} onChange={(x) => loadFile(x as Editable)}>
            <Tab value="config.sh" label="config.sh" />
            <Tab value="stations.tsv" label="stations.tsv" />
          </Tabs>
          {f?.file ? <Text muted size="xs">{f.file}{f.pc ? ' (on this PC, not in git: it counts from the next run on)' : ''}</Text> : null}
          {f?.pc ? <Text muted size="xs">The project's own rules are in .factory/ on the main branch (in factory/ until they have moved there) and change through a pull request. They can't be edited here.</Text> : null}
          {f?.problems.length ? <Callout tone="warning" title={f.text === null ? 'Cannot open the file' : 'The settings are broken'}>{f.problems.join('\n')}</Callout> : null}
          {t !== null ? <Textarea label={`${read(tab)} contents`} labelHidden rows={14} value={t} onChange={(x) => (set(text, x), set(dirty, true), set(saved, ''))} /> : null}
          {read(problems).length ? <Callout tone="danger" title="Not saved">{read(problems).join('\n')}</Callout> : null}
          <Row gap="sm">
            <Button size="sm" icon="check" disabled={!read(dirty) || read(saving)} onPress={save}>Save</Button>
            <Button size="sm" variant="outline" icon="play" disabled={read(busy) || read(dirty)} onPress={() => start('tests')}>Run tests</Button>
            {read(saved) ? <Text tone="success" size="sm">{read(saved)}</Text> : null}
          </Row>
          <Text muted size="xs">
            config.sh: time zone, chat language, shared build folder. stations.tsv: one row per station, tab separated: which bot, which models in order, the schedule. Without Codex, remove the codex: models.
          </Text>
          <JobOut kind="tests" />
        </Stack>
      ) : (
        <Text muted>Install first.</Text>
      )}
    </Step>
  )
}

function soulWord(b: BotState): string {
  if (!b.home) return 'not in Orca'
  return b.soul === 'factory' ? 'factory soul' : 'needs soul'
}

function Bots() {
  const v = read(view)
  const bots = v?.bots ?? []
  const missing = bots.filter((b) => !b.home)
  const noSoul = bots.filter((b) => b.home && b.soul !== 'factory')
  return (
    <Step n={4} title="The bot team" state={!missing.length && !noSoul.length && bots.length ? 'done' : 'todo'}>
      <Table
        label="Bots"
        maxHeight="md"
        columns={[
          { key: 'name', label: 'Bot', width: 'sm' },
          { key: 'role', label: 'Role' },
          { key: 'state', label: 'State', width: 'sm' },
          { key: 'stations', label: 'Stations' }
        ]}
        rows={bots.map((b) => ({ key: b.name, cells: { name: b.name, role: b.role, state: soulWord(b), stations: b.stations.join(', ') || '-' } }))}
      />
      {missing.length ? (
        <Stack gap="xs">
          <Text size="sm">
            Orca lets only you create bots. Copy this into any bot's chat: it offers {missing.length} card{missing.length > 1 ? 's' : ''}, and you press Create bot on each.
          </Text>
          <Row>
            <Button size="sm" variant="outline" icon="bot" onPress={() => plugin.request('bots.prompt').then((r) => set(prompt, r.prompt))}>Show the prompt</Button>
          </Row>
          {read(prompt) ? <CodeView code={read(prompt)} language="text" wrap maxHeight="md" label="Prompt for a bot chat" /> : null}
        </Stack>
      ) : null}
      <Row gap="sm">
        <Button size="sm" icon="file-text" disabled={!noSoul.length} onPress={async () => {
          const r = await call(() => plugin.request('bots.applySouls'))
          if (r) set(souls, (r.applied.length ? `Wrote the factory soul for ${r.applied.join(', ')}.${r.kept.length ? ` The old text is kept in ${r.kept.join(', ')}.` : ''}` : 'Nothing to change.') + (r.unreadable.length ? ` Could not read the SOUL.md of ${r.unreadable.join(', ')}, so it was left as it was.` : ''))
          await refresh()
        }}>Apply souls</Button>
        <Button size="sm" variant="ghost" icon="refresh" onPress={refresh}>I created them</Button>
      </Row>
      {read(souls) ? <Text size="sm" tone="success">{read(souls)}</Text> : null}
    </Step>
  )
}

function GitHub() {
  const v = read(view)
  const installed = Boolean(v?.repo?.installed)
  const j = lastJob('github')
  return (
    <Step n={5} title="GitHub labels and board" state={!installed ? 'blocked' : j?.done && j.code === 0 ? 'done' : 'todo'}>
      <Text size="sm">Creates the factory:* labels, and for the dev line the project board and the pinned digest issue. Needs gh with the project scope.</Text>
      <Row>
        <Button size="sm" icon="globe" disabled={!installed || read(busy)} onPress={() => start('github')}>Set up GitHub</Button>
      </Row>
      <JobOut kind="github" />
    </Step>
  )
}

function GoLive() {
  const v = read(view)
  const info = v?.repo
  const lv = v?.live
  const st = lv?.ok ? lv : null
  const autos = st?.automations ?? null
  const installed = Boolean(info?.installed)
  const hold = info?.hold
  const on = Boolean(autos?.length && autos.every((a) => a.enabled))
  const pausable = Boolean(st && st.scheduler !== 'stations')
  const paused = pausable && st!.paused
  return (
    <Step n={6} title="Go live" state={!installed ? 'blocked' : on && !paused ? 'done' : hold || (lv && !lv.ok) ? 'warn' : 'todo'}>
      {installed && hold ? (
        <Stack gap="xs">
          <Text size="sm">Station runs work from the main branch on GitHub. {hold}</Text>
          {info?.commitCommand ? <CodeView code={info.commitCommand} language="shell" label="Commit and push" /> : null}
        </Stack>
      ) : null}
      {lv && !lv.ok ? <Callout tone="warning" title="Cannot read the scheduler">{lv.problem}</Callout> : null}
      {st ? (
        <KeyValue items={[
          { label: 'Scheduler', value: autos === null ? 'Orca did not answer' : !autos.length ? 'not created' : on ? 'on' : 'turned off in Orca', tone: on ? 'success' : 'neutral' },
          ...(autos?.length ? [{ label: 'Automations', value: autos.map((a) => a.name).join(', ') }] : []),
          ...(pausable ? [{ label: 'Paused', value: st.paused ? 'yes' : 'no', tone: st.paused ? ('warning' as const) : ('neutral' as const) }, { label: 'Last tick', value: st.lastTick ?? '-' }] : [])
        ]} />
      ) : null}
      <Row gap="sm">
        <Button icon="rocket" disabled={!installed || Boolean(hold) || read(busy)} onPress={() => start('golive')}>{autos?.length ? 'Set up again' : 'Go live'}</Button>
        {st && pausable && autos?.length ? (
          <Button variant="outline" icon={st.paused ? 'play' : 'pause'} onPress={async () => {
            const r = await call(() => plugin.request('live.pause', { repo: read(repo), paused: !st.paused }))
            if (r && read(view)) set(view, { ...read(view)!, live: r })
          }}>{st.paused ? 'Resume' : 'Pause'}</Button>
        ) : null}
      </Row>
      <Text muted size="xs">Creates the scheduler in Orca: by default one automation on Laurie that runs every 5 minutes. It starts each station's run when there is work, and costs no tokens when there is none.</Text>
      <JobOut kind="golive" />
    </Step>
  )
}

export default function Panel() {
  const list = read(repos)
  const current = read(repo)
  const options = [...list.map((r) => ({ value: r.path, label: r.name })), ...(current && !list.some((r) => r.path === current) ? [{ value: current, label: current }] : [])]
  return (
    <Stack gap="md">
      <Row justify="between">
        <Heading>Bot Factory</Heading>
        <Button variant="ghost" size="sm" icon="refresh" onPress={refresh}>Refresh</Button>
      </Row>
      <Select label="Repository" placeholder="Choose a repository Orca knows" value={current || undefined} options={options} onChange={choose} />
      {read(error) ? <Callout tone="danger" title="That did not work">{read(error)}</Callout> : null}
      <Machine />
      <Install />
      <Configure />
      <Bots />
      <GitHub />
      <GoLive />
      <Text muted size="xs">Runs this repository's scripts on this machine as you. Nothing is created in Orca or on GitHub until you press a button.</Text>
    </Stack>
  )
}
