import { useEffect, useState } from 'react'
import { RefreshCw, Square, RotateCcw, GitPullRequest } from 'lucide-react'
import { api } from './api.js'
import { Head } from './common.jsx'
import Diff from './Diff.jsx'

// Every task the engine has run, from its persistent store: state, attempts, history, and the real log.
// Cancel stops the agent's whole process tree; Resume re-runs a task that a restart interrupted.
const FINAL = new Set(['COMPLETED', 'FAILED', 'CANCELLED'])
const when = (t) => (t ? new Date(t * 1000).toLocaleString() : '')

function Detail({ id, onChange }) {
  const [t, setT] = useState(null)
  const [err, setErr] = useState('')
  const [busy, setBusy] = useState(false)
  const [live, setLive] = useState('')
  const [diff, setDiff] = useState(null)
  const [streaming, setStreaming] = useState(false)
  useEffect(() => {
    let alive = true
    const ctl = new AbortController()
    const load = () => api.task(id).then((d) => { if (alive) setT(d); return d }).catch((e) => { if (alive) setErr(e.message) })
    setLive(''); setStreaming(false)
    load().then((d) => {
      if (!alive || !d || FINAL.has(d.state)) return
      // running: follow the log and state as they happen instead of polling
      setStreaming(true); setLive('')
      api.streamTask(id, (ev) => {
        if (!alive) return
        if (ev.log) setLive((x) => (x + ev.log).slice(-20000))
        if (ev.state) setT((cur) => (cur ? { ...cur, state: ev.state } : cur))
        if (ev.done) { setStreaming(false); load() }
      }, ctl.signal).catch((e) => { if (alive && e.name !== 'AbortError') setErr(e.message) }).finally(() => alive && setStreaming(false))
    })
    return () => { alive = false; ctl.abort() }
  }, [id])
  async function act(fn) {
    setBusy(true); setErr('')
    try { await fn(id); onChange() } catch (e) { setErr(e.message) } finally { setBusy(false) }
  }
  const opened = (t?.events || []).find((e) => e.message === 'pull request opened')
  const pr = opened?.data
  async function openPr() {
    // this pushes the task's branch to GitHub and opens a draft pull request: confirm first
    if (!window.confirm(`Push branch ${t.result?.branch || t.result?.integration_branch || ''} to GitHub and open a draft pull request?`)) return
    setBusy(true); setErr('')
    try { await api.openPr(id, { draft: true }); onChange(); setT(await api.task(id)) } catch (e) { setErr(e.message) } finally { setBusy(false) }
  }
  if (err && !t) return <p className="err">{err}</p>
  if (!t) return <p className="note">Loading.</p>
  return (
    <div className="detail">
      <div className="row" style={{ justifyContent: 'space-between' }}>
        <h3>{t.prompt}</h3>
        <div className="row">
          {!FINAL.has(t.state) && t.state !== 'QUEUED' && <button className="btn quiet" disabled={busy} onClick={() => act(api.cancelTask)}><Square size={14} /> Cancel</button>}
          {t.state === 'QUEUED' && <button className="btn" disabled={busy} onClick={() => act(api.resumeTask)}><RotateCcw size={14} /> Resume</button>}
          {t.state === 'COMPLETED' && !pr && <button className="btn" disabled={busy} onClick={openPr}><GitPullRequest size={14} /> Open pull request</button>}
        </div>
      </div>
      <p className="note">{t.repo} · state <b>{t.state}</b>{t.attempts != null ? ` · attempt ${t.attempts}` : ''}{t.running ? ' · running now' : ''}</p>
      {err && <p className="err">{err}</p>}
      <ol className="timeline">
        {(t.events || []).map((e, i) => <li key={i}><span className={`tag st-${e.state.toLowerCase()}`}>{e.state}</span> <span className="note">{when(e.ts)}</span> {e.message}</li>)}
      </ol>
      {t.result?.ok === true && <p className="note">Result: passed{t.result.branch ? ` on branch ${t.result.branch}` : ''}. Review the diff before merging.</p>}
      {(t.result?.branch || t.result?.integration_branch) && (
        <details className="override" onToggle={(e) => { if (e.target.open && !diff) api.taskDiff(id).then(setDiff).catch((x) => setDiff({ error: x.message })) }}>
          <summary>Show changes</summary>
          {!diff ? <p className="note">Loading.</p> : diff.error ? <p className="err">{diff.error}</p> : <><p className="note">{diff.range}{diff.truncated ? ' (truncated)' : ''}</p><Diff text={diff.diff} /></>}
        </details>
      )}
      {pr?.url && <p className="note">Pull request: <a href={pr.url} target="_blank" rel="noreferrer">#{pr.number}</a>{pr.draft ? ' (draft)' : ''}</p>}
      {pr?.url && <CiStatus id={id} />}
      {streaming && <p className="note"><span className="dot ok" />Live output</p>}
      {(streaming ? live : t.log) ? <pre className="log">{streaming ? live : t.log}</pre> : <p className="note">No log output yet.</p>}
    </div>
  )
}

// GitHub Actions for the task's pushed branch; read-only, checked when asked rather than polled.
function CiStatus({ id }) {
  const [ci, setCi] = useState(null)
  const [busy, setBusy] = useState(false)
  const check = () => { setBusy(true); api.taskCi(id).then(setCi).catch((e) => setCi({ available: false, reason: e.message })).finally(() => setBusy(false)) }
  useEffect(check, [id])
  if (!ci) return <p className="note">Checking CI.</p>
  if (!ci.available) return <p className="note">CI: {ci.reason}</p>
  const label = { none: 'no runs yet', running: 'running', passed: 'passed', failed: 'failed' }[ci.state]
  return (
    <p className="note">
      CI on {ci.branch}: <span className={`tag ${ci.state === 'passed' ? 'ready' : ci.state === 'failed' ? 'bad' : ''}`}>{label}</span>
      {ci.runs[0]?.url && <> · <a href={ci.runs[0].url} target="_blank" rel="noreferrer">{ci.runs[0].name}</a></>}
      <button className="link" style={{ marginLeft: 8 }} disabled={busy} onClick={check}>{busy ? 'checking' : 'check again'}</button>
    </p>
  )
}

export default function Tasks() {
  const [rows, setRows] = useState(null)
  const [err, setErr] = useState('')
  const [sel, setSel] = useState(null)
  const [n, setN] = useState(0)
  useEffect(() => {
    let live = true
    const load = () => api.tasks().then((d) => live && setRows(Array.isArray(d) ? d : [])).catch((e) => live && setErr(e.message))
    load(); const iv = setInterval(load, 5000)
    return () => { live = false; clearInterval(iv) }
  }, [n])
  return (
    <div className="section">
      <Head title="Tasks">Every task the engine has run, kept across restarts. Open one to see its history and log, stop it, or resume one a restart interrupted.</Head>
      <div className="row" style={{ marginBottom: 12, justifyContent: 'flex-end' }}>
        <button className="btn quiet" onClick={() => setN(n + 1)}><RefreshCw size={14} /> Reload</button>
      </div>
      {err && <p className="err" role="alert">Could not load tasks: {err}</p>}
      {!err && !rows && <p className="note">Loading.</p>}
      {rows && rows.length === 0 && <div className="panel"><p className="note" style={{ margin: 0 }}>No tasks yet. Start one from Fix a repo or the Task queue.</p></div>}
      {rows && rows.length > 0 && (
        <div className="split">
          <div className="panel listpanel">
            <ul className="tasklist" aria-label="Tasks">
              {rows.map((r) => (
                <li key={r.id}>
                  <button aria-current={sel === r.id ? 'true' : undefined} onClick={() => setSel(r.id)}>
                    <span className={`tag st-${r.state.toLowerCase()}`}>{r.state}{r.running ? ' ·' : ''}</span>
                    <b>{r.prompt}</b>
                    <span className="note">{r.agent || r.kind} · {when(r.created)}{r.error ? ` · ${r.error}` : ''}</span>
                  </button>
                </li>
              ))}
            </ul>
          </div>
          <div className="panel">{sel ? <Detail id={sel} onChange={() => setN(n + 1)} /> : <p className="note" style={{ margin: 0 }}>Pick a task to see its history and log.</p>}</div>
        </div>
      )}
    </div>
  )
}
