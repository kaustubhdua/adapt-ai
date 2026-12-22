import { useEffect, useState } from 'react'
import { RefreshCw } from 'lucide-react'
import { api } from './api.js'
import { CopyBtn, Head, asList } from './common.jsx'
import Compare from './Compare.jsx'

// Levels come from tools/agent_registry.py and are earned from evidence on this machine, never from a package being present.
const LADDER = ['installed', 'configured', 'connected', 'operational', 'tested']
const LEVEL_HELP = {
  available: 'Listed, but not installed or not launchable here',
  installed: 'Its program is on disk',
  configured: 'Installed, with its private config written by this platform',
  connected: 'Configured, and the gateway it talks to is answering',
  operational: 'Gave a real reply through the gateway (smoke run)',
  tested: 'Passed at least one real coding task in the bench (pytest re-run by the bench)',
  unsupported: 'Not integrated, for the reason shown',
}

export function agentStatus(a) {
  const key = a.level || 'available'
  return { key, label: key[0].toUpperCase() + key.slice(1) }
}

function Ladder({ level }) {
  const at = LADDER.indexOf(level)
  return (
    <div className="ladder" aria-label={`Status: ${level}`}>
      {LADDER.map((l, i) => <span key={l} className={i <= at ? 'on' : ''} title={`${l}: ${LEVEL_HELP[l]}`} />)}
    </div>
  )
}

function Evidence({ a }) {
  const sm = a.evidence?.smoke, b = a.evidence?.bench
  return (
    <ul className="evidence">
      {sm && <li>Smoke {sm.ok === false ? 'failed' : 'passed'} on {sm.date} with <code>{sm.model}</code>{sm.seconds ? `, ${Math.round(sm.seconds)}s` : ''}</li>}
      {b && <li>Bench: {b.passes} of {b.runs} coding tasks passed{b.last ? `, last run ${b.last}` : ''}</li>}
      {!sm && !b && a.level !== 'unsupported' && <li>No smoke run or bench result yet</li>}
      {(a.why_not_higher || []).slice(0, 2).map((w) => <li key={w} className="why">{w}</li>)}
    </ul>
  )
}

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
      <Head title="Agents">Every coding agent this platform knows, with how far each one has been proven to work on this machine. A level is only shown when there is evidence for it.</Head>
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
            const cap = a.capabilities || {}
            return (
              <li key={id} className={`card agent lv-${st.key}`}>
                <div className="card-top">
                  <h3>{a.name ?? id}</h3>
                  <span className={`tag st-${st.key}`} title={LEVEL_HELP[st.key] || ''}>{st.label}</span>
                </div>
                <div className="note">{id}{a.version ? ` · v${String(a.version).replace(/^v/, '')}` : ''} · {a.integration}</div>
                {st.key !== 'unsupported' && <Ladder level={st.key} />}
                {(a.style || cap.edit) && <p className="style-note">{a.style}{cap.edit ? <><br /><span className="note">Edits by: {cap.edit}</span></> : null}</p>}
                <Evidence a={a} />
                {LADDER.includes(st.key) && cap.role?.[0] !== 'assistant' && cap.role?.[0] !== 'editor' &&
                  <div className="cmd"><code>{cmd(id)}</code><CopyBtn text={cmd(id)} label="Copy command" /></div>}
              </li>
            )
          })}
        </ul>
      )}
      <Compare />
      <McpPanel />
    </div>
  )
}
