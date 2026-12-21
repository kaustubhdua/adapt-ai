import { useEffect, useState } from 'react'
import { RefreshCw, Square, RotateCcw } from 'lucide-react'
import { api } from './api.js'
import { Head } from './common.jsx'

// Every task the engine has run, from its persistent store: state, attempts, history, and the real log.
// Cancel stops the agent's whole process tree; Resume re-runs a task that a restart interrupted.
const FINAL = new Set(['COMPLETED', 'FAILED', 'CANCELLED'])
const when = (t) => (t ? new Date(t * 1000).toLocaleString() : '')

function Detail({ id, onChange }) {
  const [t, setT] = useState(null)
  const [err, setErr] = useState('')
  const [busy, setBusy] = useState(false)
  useEffect(() => {
    let live = true
    const load = () => api.task(id).then((d) => live && setT(d)).catch((e) => live && setErr(e.message))
    load(); const iv = setInterval(load, 4000)
    return () => { live = false; clearInterval(iv) }
  }, [id])
  async function act(fn) {
    setBusy(true); setErr('')
    try { await fn(id); onChange() } catch (e) { setErr(e.message) } finally { setBusy(false) }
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
        </div>
      </div>
      <p className="note">{t.repo} · state <b>{t.state}</b>{t.attempts != null ? ` · attempt ${t.attempts}` : ''}{t.running ? ' · running now' : ''}</p>
      {err && <p className="err">{err}</p>}
      <ol className="timeline">
        {(t.events || []).map((e, i) => <li key={i}><span className={`tag st-${e.state.toLowerCase()}`}>{e.state}</span> <span className="note">{when(e.ts)}</span> {e.message}</li>)}
      </ol>
      {t.result?.ok === true && <p className="note">Result: passed{t.result.branch ? ` on branch ${t.result.branch}` : ''}. Review the diff before merging.</p>}
      {t.log ? <pre className="log">{t.log}</pre> : <p className="note">No log output yet.</p>}
    </div>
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
