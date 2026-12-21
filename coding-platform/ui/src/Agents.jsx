import { useEffect, useState } from 'react'
import { RefreshCw } from 'lucide-react'
import { api } from './api.js'
import { CopyBtn, Head, asList } from './common.jsx'

// verified > configured > installed > not wired. Unknown values are shown as sent, never guessed.
const LABELS = { verified: 'Verified', configured: 'Configured', installed: 'Installed', nowired: 'Not wired' }
const HELP = {
  verified: 'Wired to the gateway and run successfully here',
  configured: 'Wired to the gateway, not yet run here',
  installed: 'Installed, but not wired to the gateway',
  nowired: 'Not wired to the gateway',
}

export function agentStatus(a) {
  const raw = a.status ?? a.wired_status ?? a.wired
  if (raw === true) return { key: 'configured', label: LABELS.configured }
  if (raw === false || raw == null || raw === '') return { key: 'nowired', label: LABELS.nowired }
  const s = String(raw).toLowerCase()
  if (s.includes('verif')) return { key: 'verified', label: LABELS.verified }
  if (s.includes('config') || s === 'wired') return { key: 'configured', label: LABELS.configured }
  if (s.includes('not') || s.includes('no ') || s === 'unwired' || s === 'none') return { key: 'nowired', label: LABELS.nowired }
  if (s.includes('install')) return { key: 'installed', label: LABELS.installed }
  return { key: 'other', label: String(raw) }
}

// "verified: answered a one-word prompt ..." carries the caveat after the colon; show it instead of dropping it.
const caveat = (a) => { const raw = a.status ?? a.wired_status ?? a.wired; return typeof raw === 'string' && raw.includes(':') ? raw.slice(raw.indexOf(':') + 1).trim() : '' }

// Tools (MCP): shown only when the server has /api/mcp. Names, type and status only; commands, args and env are never printed.
function McpPanel() {
  const [rows, setRows] = useState(null)
  useEffect(() => {
    api.mcp().then((d) => {
      const src = Array.isArray(d) ? d : d?.servers && !Array.isArray(d.servers) ? Object.entries(d.servers).map(([name, v]) => ({ name, ...v })) : asList(d, 'servers')
      setRows(src)
    }).catch(() => setRows(null))
  }, [])
  if (!rows) return null
  return (
    <div className="panel" style={{ marginTop: 14 }}>
      <h3 style={{ margin: 0, font: '600 16px var(--display)' }}>Tools (MCP)</h3>
      {rows.length === 0 ? <p className="note" style={{ margin: '6px 0 0' }}>No MCP servers configured.</p> : (
        <ul className="mcp">{rows.map((r) => <li key={r.name ?? r.id}><b>{r.name ?? r.id}</b><span className="tag">{r.type || 'server'}</span><span className="note">{r.status || ''}</span></li>)}</ul>
      )}
    </div>
  )
}

const q = (p) => (/\s/.test(p) ? `"${p}"` : p)

export default function Agents() {
  const [rows, setRows] = useState(null)
  const [err, setErr] = useState('')
  const [repo, setRepo] = useState('')
  const [n, setN] = useState(0)

  useEffect(() => {
    let live = true
    setRows(null); setErr('')
    api.agents().then((d) => live && setRows(asList(d, 'agents'))).catch((e) => live && setErr(e.message))
    return () => { live = false }
  }, [n])

  const cmd = (id) => `scripts\\ai.ps1 agent ${id} ${repo.trim() ? q(repo.trim()) : '<repo>'}`

  return (
    <div className="section">
      <Head title="Agents">Every coding agent registered with this setup. Run one on a repo from PowerShell; it works in a throwaway copy on its own branch, like Fix a repo does.</Head>
      <div className="row" style={{ marginBottom: 12 }}>
        <label className="field"><span>Repo folder used in the commands below</span><input value={repo} onChange={(e) => setRepo(e.target.value)} placeholder="D:\code\my-project" /></label>
        <button className="btn quiet" style={{ alignSelf: 'flex-end' }} onClick={() => setN(n + 1)}><RefreshCw size={14} /> Reload</button>
      </div>
      {err && (
        <div className="panel" role="alert">
          <p className="err" style={{ margin: 0 }}>Could not load agents: {err}</p>
          <p className="note" style={{ marginBottom: 0 }}>The server may not have the <code>/api/agents</code> endpoint yet, or it is not running. Run <code>scripts\ai.ps1 agents</code> to see the same list in PowerShell.</p>
        </div>
      )}
      {!err && !rows && <p className="note" role="status">Loading.</p>}
      {rows && rows.length === 0 && <div className="panel"><p className="note" style={{ margin: 0 }}>The server answered but lists no agents.</p></div>}
      {rows && rows.length > 0 && (
        <ul className="cards" aria-label="Coding agents">
          {rows.map((a) => {
            const st = agentStatus(a)
            const id = a.id ?? a.name
            return (
              <li key={id} className="card">
                <div className="card-top">
                  <h3>{a.name ?? id}</h3>
                  <span className={`tag st-${st.key}`} title={HELP[st.key] || ''}>{st.label}</span>
                </div>
                <div className="note">{id}{a.version ? ` · v${String(a.version).replace(/^v/, '')}` : ''}</div>
                <p className="style-note">{a.style || 'No style note.'}</p>
                {caveat(a) && <p className="note" style={{ margin: 0 }}>{caveat(a)}</p>}
                <div className="cmd"><code>{cmd(id)}</code><CopyBtn text={cmd(id)} label="Copy command" /></div>
              </li>
            )
          })}
        </ul>
      )}
      <McpPanel />
    </div>
  )
}
