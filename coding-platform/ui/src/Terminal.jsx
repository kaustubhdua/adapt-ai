import { useEffect, useRef, useState } from 'react'
import { Play, Trash2 } from 'lucide-react'
import { api, hosted } from './api.js'
import { Head } from './common.jsx'

const KEY = 'kd-repo-path'

// One command at a time inside a repository, with a time limit. Commands that destroy data ask first; commands that
// could expose secrets are refused by the engine. Only on the engine's own page, never from the hosted site.
export default function Terminal() {
  const [repo, setRepo] = useState(() => localStorage.getItem(KEY) || '')
  const [cmd, setCmd] = useState('')
  const [hist, setHist] = useState([])
  const [busy, setBusy] = useState(false)
  const end = useRef(null)
  useEffect(() => { end.current?.scrollIntoView({ block: 'end' }) }, [hist])

  async function run(e, confirm = false) {
    e?.preventDefault()
    const c = cmd.trim()
    if (!c || !repo.trim() || busy) return
    localStorage.setItem(KEY, repo.trim())
    setBusy(true)
    try {
      const r = await api.terminal({ repo: repo.trim(), cmd: c, confirm })
      setHist((h) => [...h, { cmd: c, ...r }]); setCmd('')
    } catch (x) {
      if (/confirm it first/.test(x.message) && window.confirm(`"${c}" can destroy data or rewrite history. Run it anyway?`)) {
        setBusy(false); return run(null, true)
      }
      setHist((h) => [...h, { cmd: c, error: x.message }])
    } finally { setBusy(false) }
  }

  if (hosted()) return <div className="section"><Head title="Terminal">The terminal only works on the engine's own page on that PC, not from the hosted site.</Head></div>
  return (
    <div className="section">
      <Head title="Terminal">Run a command inside a repository: tests, builds, git status. Each command has a 2-minute limit. Commands that delete data or rewrite history ask first; commands that could print secrets are refused.</Head>
      <div className="panel term">
        <label className="field" style={{ marginBottom: 10 }}><span>Repository folder</span><input value={repo} onChange={(e) => setRepo(e.target.value)} placeholder="D:\code\my-project" /></label>
        <div className="term-out" aria-live="polite">
          {hist.length === 0 && <p className="note">Try <code>git status</code> or <code>python -m pytest -q</code>.</p>}
          {hist.map((h, i) => (
            <div key={i} className="term-entry">
              <div className="term-cmd">&gt; {h.cmd}</div>
              {h.error ? <div className="err">{h.error}</div> : <pre>{h.output || '(no output)'}{h.truncated ? '\n… (output truncated)' : ''}</pre>}
              {!h.error && <div className="note">{h.timed_out ? 'stopped at the time limit' : `exit ${h.exit}`} · {h.seconds}s</div>}
            </div>
          ))}
          <div ref={end} />
        </div>
        <form className="row" style={{ marginTop: 10 }} onSubmit={run}>
          <input className="term-input" value={cmd} onChange={(e) => setCmd(e.target.value)} placeholder="command" aria-label="Command" spellCheck="false" />
          <button className="btn" disabled={busy || !cmd.trim() || !repo.trim()}><Play size={14} /> {busy ? 'Running' : 'Run'}</button>
          <button type="button" className="btn quiet" onClick={() => setHist([])} disabled={!hist.length}><Trash2 size={14} /> Clear</button>
        </form>
      </div>
    </div>
  )
}
