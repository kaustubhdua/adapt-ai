import { useEffect, useRef, useState } from 'react'
import { Send, Square, FolderOpen, Plus, Check, X, ChevronRight } from 'lucide-react'
import { api } from './api.js'
import { useAutoPlan } from './Auto.jsx'
import { reduced } from './common.jsx'
import Shimmer from './Shimmer.jsx'
import Diff from './Diff.jsx'
import { signalBusy } from './SignalField.jsx'

// One conversation per folder: ask a question and get an answer, or describe a change and watch an agent
// make it. Every change runs on its own branch; the next request builds on the last one, and Keep merges the result into
// the branch you have checked out. Nothing touches your folder until you press Keep.

const RECENT = 'kd-code-recent'
const sessKey = (f) => 'kd-code-session:' + f.toLowerCase()
const load = (k, d) => { try { return JSON.parse(localStorage.getItem(k)) ?? d } catch { return d } }
const save = (k, v) => { try { localStorage.setItem(k, JSON.stringify(v)) } catch { /* storage full: keep going in memory */ } }
const uid = () => Date.now().toString(36) + Math.random().toString(36).slice(2, 6)
const FINAL = new Set(['COMPLETED', 'FAILED', 'CANCELLED'])
const EDIT_WORDS = /\b(fix|add|change|update|implement|refactor|rename|remove|delete|write|create|make|build|convert|replace|move)\b/i

// Auto mode: questions are answered, everything else edits files.
function decide(mode, plan, text) {
  if (mode !== 'auto') return mode            // 'ask', 'edit' or 'panel' (several models answer and check each other)
  if (plan?.task_type === 'explain') return 'ask'
  if (/\?\s*$/.test(text) && !EDIT_WORDS.test(text)) return 'ask'
  return 'edit'
}

// The branch the next change starts from: the newest change that is not discarded and not yet kept.
function baseFor(turns) {
  for (let i = turns.length - 1; i >= 0; i--) {
    const t = turns[i]
    if (t.kind !== 'edit' || t.discarded || !t.branch || !t.files?.length) continue
    return t.kept ? 'HEAD' : t.branch
  }
  return 'HEAD'
}

const STATE_WORDS = { QUEUED: 'Waiting to start', PLANNING: 'Planning', ANALYSING: 'Reading the code', ASSIGNED: 'Starting the agent',
  EXECUTING: 'Editing files', TESTING: 'Running the tests', DEBUGGING: 'Fixing test failures', REVIEWING: 'Reviewing the change' }

const filesFromStat = (diff) => (diff || '').split('\n').map((l) => l.match(/^\s(\S.*?)\s+\|\s+(\d+|Bin)/)).filter(Boolean).map((m) => m[1])

function subtasksFromLog(subs, log) {
  return (subs || []).map((s) => {
    const done = log.match(new RegExp(`^subtask ${s.id}: (\\S+) in [\\d.]+s.*?(its tests pass|its tests: \\d+ passed, \\d+ failing)?$`, 'm'))
    const round = [...log.matchAll(new RegExp(`subtask ${s.id} round (\\d+): (.+)`, 'g'))].pop()
    return { ...s, status: done ? done[1] : round ? 'running' : 'waiting', note: done ? (done[2] || '') : round ? round[2] : '' }
  })
}

function Elapsed({ since }) {
  const [, tick] = useState(0)
  useEffect(() => { const t = setInterval(() => tick((n) => n + 1), 1000); return () => clearInterval(t) }, [])
  const s = Math.max(0, Math.round((Date.now() - since) / 1000))
  return <span className="tnum">{s >= 60 ? `${Math.floor(s / 60)}m ${s % 60}s` : `${s}s`}</span>
}

// `inline code` as <code>, plain text otherwise (no HTML from the model is ever injected).
const inline = (s) => s.split(/(`[^`\n]+`)/).map((x, j) => (x.length > 2 && x[0] === '`' && x.at(-1) === '`' ? <code key={j}>{x.slice(1, -1)}</code> : x))

function Answer({ text }) {
  return text.split(/```/).map((p, i) => {
    if (i % 2 === 0) return p.trim() ? <p key={i}>{inline(p.trim())}</p> : null
    const nl = p.indexOf('\n')
    return <pre key={i} className="code-block">{(nl > -1 ? p.slice(nl + 1) : p).replace(/\n$/, '')}</pre>
  })
}

function EditTurn({ turn, update, latest, onKeep, keeping }) {
  const [open, setOpen] = useState(false)
  const [live, setLive] = useState('')
  const [phase, setPhase] = useState('')
  const box = useRef(null)
  const running = turn.status === 'running'

  useEffect(() => {
    if (!turn.taskId || !running) return
    const ctl = new AbortController()
    let alive = true
    let retries = 0
    // The stream can drop (sleep, network, a proxy); the task keeps running in the engine. Reconnect until it is really over.
    const follow = () => {
      setLive('')                                  // the engine replays the whole log on every connection
      api.streamTask(turn.taskId, (ev) => {
        if (!alive) return
        retries = 0
        if (ev.log) setLive((x) => (x + ev.log).slice(-20000))
        if (ev.state) setPhase(ev.state)
      }, ctl.signal).then(check, (e) => { if (e.name !== 'AbortError') check() })
    }
    const check = async () => {
      if (!alive) return
      try {
        const t = await api.task(turn.taskId)
        if (FINAL.has(t.state)) return finish(t)
      } catch { /* engine restarting: try again */ }
      if (!alive) return
      if (++retries > 40) return update({ status: 'failed', why: 'lost contact with the engine; the task may still be running (see All tasks)' })
      setTimeout(() => alive && follow(), Math.min(1000 * retries, 10000))
    }
    const finish = async (t) => {
      try {
        const r = t.result || {}
        const branch = r.branch || r.integration_branch || ''
        let diff = '', files = []
        if (branch) { try { diff = (await api.taskDiff(turn.taskId)).diff || ''; files = filesFromStat(diff) } catch { /* no change */ } }
        const tests = r.tests_passed ?? (r.attempts || []).find((a) => a.ok)?.tests_passed
        const why = r.failure || (r.attempts || []).slice(-1)[0]?.failure || (t.state === 'CANCELLED' ? 'stopped'
          : (t.events || []).slice(-1)[0]?.message || '')
        if (alive) update({ status: t.state === 'CANCELLED' ? 'stopped' : r.ok ? 'done' : 'failed', branch, diff, files, tests, why,
          log: (t.log || '').slice(-20000), seconds: Math.round((Date.now() - turn.started) / 1000) })
      } catch (e) { if (alive) update({ status: 'failed', why: e.message }) }
    }
    follow()
    return () => { alive = false; ctl.abort() }
  }, [turn.taskId, running])

  useEffect(() => { if (box.current) box.current.scrollTop = box.current.scrollHeight }, [live, open])

  const log = (running ? live : turn.log || '').split('\n').filter((l) => !l.startsWith('RESULT:')).join('\n')   // the machine-readable line is for the engine
  const tail = log.split('\n').filter((l) => l.trim()).slice(-8).join('\n')
  const subs = subtasksFromLog(turn.subtasks, log)
  const changed = turn.files?.length > 0

  return (
    <div className="ct-ai">
      {turn.route && <p className="ct-route">{turn.route}</p>}
      {subs.length > 0 && (
        <ol className="ct-subs" aria-label="Steps">
          {subs.map((s) => (
            <li key={s.id} className={`sub-${s.status}`}>
              <span className="sub-dot" aria-hidden="true" /><code>{s.files.join(', ')}</code>
              <span className="note">{s.status === 'waiting' ? 'waiting' : s.status === 'running' ? s.note : s.status === 'done' ? (s.note || 'done') : s.status}</span>
            </li>
          ))}
        </ol>
      )}
      {running && (
        <div className="ct-status" role="status">
          <Shimmer text={STATE_WORDS[phase] || 'Working'} speed={reduced ? 0 : 3} /> <span className="note">· <Elapsed since={turn.started} /></span>
          <button className="btn quiet sm" onClick={() => api.cancelTask(turn.taskId).catch(() => {})}><Square size={12} /> Stop</button>
        </div>
      )}
      {(log || running) && (
        <div className="ct-term">
          <pre ref={box} className={open ? 'full' : ''} aria-label="Agent output">{(open ? log : tail) || 'Starting…'}</pre>
          {log && <button className="link sm" onClick={() => setOpen(!open)} aria-expanded={open}>{open ? 'Show less' : 'Show all output'}</button>}
        </div>
      )}
      {!running && (
        <div className={`ct-result ${turn.status}`}>
          {turn.status === 'done' && changed && <p><b>Changed {turn.files.length} file{turn.files.length > 1 ? 's' : ''}</b>{turn.tests === true ? ', tests pass' : turn.tests === false ? ', tests still fail' : ''} <span className="note">· {turn.seconds}s</span></p>}
          {turn.status === 'done' && !changed && <p><b>Finished without changing any file.</b></p>}
          {turn.status === 'failed' && <p><b>Couldn’t finish.</b> {turn.why ? <span className="note">{turn.why}</span> : null}{changed ? <span className="note"> Its partial change is below.</span> : null}</p>}
          {turn.status === 'stopped' && <p><b>Stopped.</b></p>}
          {changed && (
            <details className="ct-diff" open={turn.diff.length < 12000}>
              <summary><ChevronRight size={14} /> {turn.files.join(', ')}</summary>
              <Diff text={turn.diff} />
            </details>
          )}
          {changed && turn.kept && <p className="ct-kept"><Check size={14} /> Kept: merged into <b>{turn.kept}</b>.</p>}
          {changed && turn.discarded && <p className="note">Discarded. Your next request starts from before this change. (Its branch <code>{turn.branch}</code> is kept, in case.)</p>}
          {changed && !turn.kept && !turn.discarded && (latest ? (
            <div className="row ct-actions">
              <button className="btn" onClick={onKeep} disabled={keeping}><Check size={14} /> {keeping ? 'Merging…' : 'Keep changes'}</button>
              <button className="btn quiet" onClick={() => update({ discarded: true })} disabled={keeping}><X size={14} /> Discard</button>
              <span className="note">Keep merges this{turn.chained ? ' and the earlier changes it builds on' : ''} into the branch your folder is on. Or just ask for more changes.</span>
            </div>
          ) : <p className="note">Included in the newer change below.</p>)}
        </div>
      )}
    </div>
  )
}

export default function Code({ gw, onHistory }) {
  const [folder, setFolder] = useState(() => load(RECENT, [])[0] || '')
  const [draftFolder, setDraftFolder] = useState(folder)
  const [recent, setRecent] = useState(() => load(RECENT, []))
  const [turns, setTurns] = useState(() => (folder ? load(sessKey(folder), []) : []))
  const [test, setTest] = useState(() => (folder ? load(sessKey(folder) + ':test', '') : ''))
  const [input, setInput] = useState('')
  const [mode, setMode] = useState('auto')
  const [err, setErr] = useState('')
  const [keeping, setKeeping] = useState(false)
  const [asking, setAsking] = useState(false)
  const end = useRef(null)
  const thread = useRef(null)
  const ta = useRef(null)
  const ctl = useRef(null)
  const planSt = useAutoPlan(input, folder)
  const busy = asking || turns.some((t) => t.status === 'running')
  const will = decide(mode, planSt.plan, input)

  useEffect(() => { if (folder) save(sessKey(folder), turns) }, [turns, folder])
  useEffect(() => { if (folder) save(sessKey(folder) + ':test', test) }, [test, folder])
  // Follow the bottom like a terminal: a new request always scrolls into view; growing output keeps you pinned only while
  // you are already at the bottom, so scrolling up to read is never yanked away.
  const pinned = useRef(true)
  useEffect(() => {
    const onScroll = () => { pinned.current = window.innerHeight + window.scrollY >= document.documentElement.scrollHeight - 160 }
    window.addEventListener('scroll', onScroll, { passive: true })
    const ro = new ResizeObserver(() => { if (pinned.current) window.scrollTo({ top: document.documentElement.scrollHeight }) })
    if (thread.current) ro.observe(thread.current)
    return () => { window.removeEventListener('scroll', onScroll); ro.disconnect() }
  }, [])
  useEffect(() => { pinned.current = true; end.current?.scrollIntoView({ block: 'end', behavior: reduced ? 'auto' : 'smooth' }) }, [turns.length])
  useEffect(() => { signalBusy(busy); return () => signalBusy(false) }, [busy])
  useEffect(() => { const el = ta.current; if (el) { el.style.height = 'auto'; el.style.height = Math.min(el.scrollHeight, 220) + 'px' } }, [input])

  async function openFolder(f) {
    f = (f || '').trim().replace(/^"|"$/g, '')
    if (!f) return
    setErr('')
    try { await api.files({ repo: f, path: '' }) } catch (e) { setErr(`Can’t open that folder: ${e.message}`); return }
    const r = [f, ...recent.filter((x) => x.toLowerCase() !== f.toLowerCase())].slice(0, 8)
    setRecent(r); save(RECENT, r)
    setFolder(f); setDraftFolder(f); setTurns(load(sessKey(f), [])); setTest(load(sessKey(f) + ':test', ''))
  }

  const update = (id) => (patch) => setTurns((ts) => ts.map((t) => (t.id === id ? { ...t, ...patch } : t)))

  async function send() {
    const text = input.trim()
    if (!text || busy) return
    const kind = decide(mode, planSt.plan, text)
    if (kind === 'edit' && !folder) { setErr('Open a project folder first, so the agent knows what to change.'); return }
    setErr(''); setInput('')
    const id = uid()
    if (kind === 'ask') return ask(id, text)
    if (kind === 'panel') return crossCheck(id, text)
    const base = baseFor(turns)
    setTurns((ts) => [...ts, { id, kind, text, status: 'running', started: Date.now(), chained: base !== 'HEAD' }])
    try {
      const r = await api.startTask({ repo: folder, prompt: text, test: test || undefined, agent: 'auto', gateway: !!gw?.up, base })
      const route = r.mode === 'split' ? `Split into ${r.subtasks.length} steps, one per file, in dependency order.`
        : [r.agent && `Agent: ${r.agent}`, r.skill && `skill: ${r.skill}`, r.failover?.length > 1 && `falls back to ${r.failover.slice(1).join(', ')}`].filter(Boolean).join(' · ')
      update(id)({ taskId: r.id, route, subtasks: r.subtasks })
    } catch (e) { update(id)({ status: 'failed', why: e.message }) }
  }

  async function ask(id, text) {
    const history = turns.filter((t) => t.kind === 'ask' && t.answer).flatMap((t) => [{ role: 'user', content: t.text }, { role: 'assistant', content: t.answer }])
    setTurns((ts) => [...ts, { id, kind: 'ask', text, answer: '', status: 'running' }])
    setAsking(true)
    ctl.current = new AbortController()
    let answer = ''
    try {
      await api.chat({ messages: [...history.slice(-8), { role: 'user', content: text }], repo: folder || undefined, use_context: !!folder,
        via: gw?.up ? 'gateway' : 'local', skill: 'auto' }, (ev) => {
        if (ev.route) update(id)({ who: ev.route.model })
        if (ev.delta) { answer += ev.delta; update(id)({ answer }) }
        if (ev.error) { answer += `\n\n${ev.error}`; update(id)({ answer }) }
      }, ctl.current.signal)
      update(id)({ status: 'done' })
    } catch (e) { update(id)({ status: e.name === 'AbortError' ? 'stopped' : 'failed', why: e.message }) } finally { setAsking(false) }
  }

  async function crossCheck(id, text) {
    setTurns((ts) => [...ts, { id, kind: 'panel', text, status: 'running', members: [], stage: 'Asking each model on its own' }])
    setAsking(true)
    ctl.current = new AbortController()
    const members = {}
    const show = () => update(id)({ members: Object.values(members) })
    try {
      await api.panel({ question: text, repo: folder || undefined }, (ev) => {
        if (ev.stage === 'answer') ev.members.forEach((m) => { members[m.id] = { ...m, state: 'waiting' } })
        if (ev.stage === 'answered' || ev.stage === 'revised') { members[ev.member] = { ...members[ev.member], state: ev.stage, short: ev.short }; update(id)({ stage: ev.stage === 'revised' ? 'Each model is checking the others' : 'Asking each model on its own' }) }
        if (ev.stage === 'failed' && members[ev.member]) members[ev.member] = { ...members[ev.member], state: 'failed', short: ev.error }
        if (ev.stage === 'skip' && members[ev.member]) members[ev.member] = { ...members[ev.member], state: 'skipped', short: 'Skipped to stay in the time budget' }
        if (ev.stage === 'compare') update(id)({ stage: 'Comparing the answers' })
        if (ev.stage === 'debate') update(id)({ stage: 'They disagree, so each one checks the others' })
        if (ev.stage === 'doubt') update(id)({ stage: 'Trying to prove the agreed answer wrong', doubt: ev })
        if (ev.stage === 'final') update(id)({ result: ev, status: 'done' })
        if (ev.stage === 'error') update(id)({ status: 'failed', why: ev.error })
        show()
      }, ctl.current.signal)
      setTurns((ts) => ts.map((t) => (t.id === id && t.status === 'running' ? { ...t, status: 'failed', why: 'The connection closed before the answer was ready.' } : t)))
    } catch (e) { update(id)({ status: e.name === 'AbortError' ? 'stopped' : 'failed', why: e.message }) } finally { setAsking(false) }
  }

  async function keep(turn) {
    setKeeping(true); setErr('')
    try {
      const r = await api.keepTask(turn.taskId)
      setTurns((ts) => ts.map((t) => (t.kind === 'edit' && t.files?.length && !t.discarded && !t.kept ? { ...t, kept: r.into } : t)))
    } catch (e) { setErr(e.message) } finally { setKeeping(false) }
  }

  const latestChange = [...turns].reverse().find((t) => t.kind === 'edit' && t.files?.length && !t.discarded)?.id
  const name = folder ? folder.replace(/[\\/]+$/, '').split(/[\\/]/).pop() : ''

  return (
    <div className="codeview">
      <header className="ct-top">
        <form className="ct-folder" onSubmit={(e) => { e.preventDefault(); openFolder(draftFolder) }}>
          <FolderOpen size={15} aria-hidden="true" />
          <input value={draftFolder} onChange={(e) => setDraftFolder(e.target.value)} list="kd-recent" placeholder="Project folder, e.g. D:\projects\my-app" aria-label="Project folder" spellCheck="false" />
          <datalist id="kd-recent">{recent.map((r) => <option key={r} value={r} />)}</datalist>
          {draftFolder.trim() && draftFolder.trim() !== folder && <button className="btn sm">Open</button>}
        </form>
        <input className="ct-test" value={test} onChange={(e) => setTest(e.target.value)} placeholder="Test command (optional)" aria-label="Test command" spellCheck="false" disabled={!folder} />
        <span className="ct-where" title={gw?.up ? 'Requests go to free cloud models first and fall back to this PC' : 'Only the local model is used: slower'}>
          <span className={`dot ${gw?.up ? 'ok' : ''}`} />{gw?.up ? 'Free models + this PC' : 'This PC only'}
        </span>
        {turns.length > 0 && <button className="btn quiet sm" onClick={() => { if (busy) return; setTurns([]) }} disabled={busy} title="Start a fresh conversation for this folder"><Plus size={13} /> New</button>}
      </header>

      <div className="ct-thread" ref={thread} aria-live="polite">
        {turns.length === 0 && (
          <div className="ct-empty">
            <h2>{name ? `What should we do in ${name}?` : 'Open a project to start'}</h2>
            <p className="note">{name ? 'Ask about the code, or describe a change. Changes run on their own branch; you review them and press Keep.'
              : 'Type the folder path above. It must be a git repository.'}</p>
            {name && (
              <div className="chips">
                {['How is this project structured?', 'Run the tests and fix whatever fails', 'Add tests for the main module'].map((s) => (
                  <button key={s} className="chip" onClick={() => { setInput(s); ta.current?.focus() }}>{s}</button>
                ))}
              </div>
            )}
          </div>
        )}
        {turns.map((t) => (
          <div key={t.id} className="ct-turn">
            <div className="ct-user"><span aria-hidden="true">›</span><p>{t.text}</p></div>
            {t.kind === 'ask' ? (
              <div className="ct-ai">
                {t.who && <p className="ct-route">{t.who}</p>}
                {t.answer ? <Answer text={t.answer} /> : t.status === 'running' ? <Shimmer text="Thinking" speed={reduced ? 0 : 3} /> : null}
                {t.status === 'failed' && <p className="err">{t.why}</p>}
              </div>
            ) : t.kind === 'panel' ? (
              <PanelTurn turn={t} />
            ) : (
              <EditTurn turn={t} update={update(t.id)} latest={t.id === latestChange} onKeep={() => keep(t)} keeping={keeping} />
            )}
          </div>
        ))}
        <div ref={end} className="ct-end" />
      </div>

      <div className="ct-compose">
        {err && <p className="err" role="alert">{err}</p>}
        <div className="ct-box">
          <textarea ref={ta} rows={1} value={input} onChange={(e) => setInput(e.target.value)} aria-label="Message"
            placeholder={busy ? 'Working… you can type your next request' : folder ? 'Ask a question or describe a change' : 'Ask anything, or open a folder to make changes'}
            onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); send() } }} />
          {asking ? <button className="btn quiet" onClick={() => ctl.current?.abort()} aria-label="Stop"><Square size={14} /></button>
            : <button className="btn" onClick={send} disabled={!input.trim() || busy} aria-label="Send"><Send size={14} /></button>}
        </div>
        <div className="ct-hint">
          <div className="seg sm" role="group" aria-label="What to do with the message">
            {[['auto', 'Auto', 'Answers questions, changes files for everything else'], ['ask', 'Ask', 'One model answers, nothing changes'], ['panel', 'Cross-check', 'Several models answer on their own, check each other, and say how sure they are'], ['edit', 'Edit', 'Changes files on a new branch']].map(([k, l, tip]) => <button key={k} aria-pressed={mode === k} onClick={() => setMode(k)} title={tip}>{l}</button>)}
          </div>
          <span className="note">{!input.trim() ? 'Enter sends · Shift+Enter for a new line' : will === 'ask' ? 'Will answer, without changing files' : will === 'panel' ? 'Several models will answer and check each other; slower on this PC' : folder ? `Will change files in ${name}` : 'Needs a folder to change files'}</span>
          {onHistory && <button className="link sm" onClick={onHistory}>All tasks</button>}
        </div>
      </div>
    </div>
  )
}

const LEVEL = { high: 'Confident', medium: 'Fairly sure', low: 'Not sure' }

function PanelTurn({ turn }) {
  const r = turn.result
  return (
    <div className="ct-ai">
      <ul className="pn-members">
        {(turn.members || []).map((m) => (
          <li key={m.id} className={`pn-m ${m.state}`}>
            <span className="pn-who">{m.model}</span>
            <span className="pn-said">{m.state === 'waiting' ? (turn.status === 'running' ? 'Thinking…' : '—') : m.short}</span>
          </li>
        ))}
      </ul>
      {turn.status === 'running' && <Shimmer text={turn.stage || 'Working'} speed={reduced ? 0 : 3} />}
      {r && (
        <>
          <p className={`pn-level ${r.confidence}`}><strong>{LEVEL[r.confidence]}</strong> — {r.why}</p>
          <Answer text={r.answer.replace(/^\s*[*_#>\s]*ANSWER[*_\s]*:[*_\s]*/i, '')} />
          {r.disagreements?.length > 0 && (
            <details className="pn-more"><summary>Where they disagreed</summary><ul>{r.disagreements.map((d, i) => <li key={i}>{d}</li>)}</ul></details>
          )}
          {r.doubt && (
            <details className="pn-more"><summary>{r.doubt.holds === false ? 'The challenge found a real doubt' : 'The answer survived a challenge'}</summary><Answer text={r.doubt.text} /></details>
          )}
          <p className="ct-route">{r.answers.length} models · {r.calls} calls · {Math.round(r.seconds)} s</p>
        </>
      )}
      {turn.status === 'failed' && <p className="err">{turn.why}</p>}
      {turn.status === 'stopped' && <p className="note">Stopped.</p>}
    </div>
  )
}
