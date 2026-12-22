import { useEffect, useState } from 'react'
import { api } from './api.js'

// Agents side by side on identical tasks. Each cell is one recorded bench run; the bench re-ran pytest itself.
export default function Compare() {
  const [d, setD] = useState(null)
  const [model, setModel] = useState('')
  useEffect(() => { api.bench().then((x) => { setD(x); const ms = [...new Set(x.runs.map((r) => r.model))]; setModel(ms[0] || '') }).catch(() => setD({ tasks: {}, runs: [] })) }, [])
  if (!d) return null
  const models = [...new Set(d.runs.map((r) => r.model))]
  const runs = d.runs.filter((r) => r.model === model)
  if (!runs.length) return <div className="panel" style={{ marginTop: 14 }}><h3 className="panel-title">Agent comparison</h3><p className="note">No bench runs yet. Run <code>python tools\agents_bench.py run aider</code>.</p></div>
  const tasks = Object.keys(d.tasks).filter((t) => runs.some((r) => r.task === t)).sort((a, b) => Number(a) - Number(b))
  const agents = [...new Set(runs.map((r) => r.agent))].sort((a, b) => runs.filter((r) => r.agent === b && r.pass).length - runs.filter((r) => r.agent === a && r.pass).length)
  const cell = (a, t) => runs.filter((r) => r.agent === a && r.task === t).sort((x, y) => (y.date || '').localeCompare(x.date || ''))[0]
  return (
    <div className="panel" style={{ marginTop: 14, overflowX: 'auto' }}>
      <div className="row" style={{ justifyContent: 'space-between' }}>
        <h3 className="panel-title" style={{ margin: 0 }}>Agent comparison on identical tasks</h3>
        {models.length > 1 && <select value={model} onChange={(e) => setModel(e.target.value)} style={{ width: 'auto' }} aria-label="Model">{models.map((m) => <option key={m}>{m}</option>)}</select>}
      </div>
      <p className="note">Model <code>{model}</code>. Pass means the bench re-ran pytest after the agent finished and it passed.</p>
      <table className="compare">
        <thead><tr><th>Agent</th>{tasks.map((t) => <th key={t} title={d.tasks[t]}>{t}</th>)}<th>Passed</th></tr></thead>
        <tbody>{agents.map((a) => (
          <tr key={a}><td>{a}</td>
            {tasks.map((t) => { const c = cell(a, t); return <td key={t} className={c ? (c.pass ? 'ok' : 'bad') : ''} title={c ? `${c.date}, ${c.seconds}s${c.timeout ? ', timed out' : ''}` : 'not run'}>{c ? (c.pass ? 'pass' : c.timeout ? 'timeout' : 'fail') : '·'}</td> })}
            <td>{runs.filter((r) => r.agent === a && r.pass).length}/{runs.filter((r) => r.agent === a).length}</td></tr>
        ))}</tbody>
      </table>
      <p className="note" style={{ marginBottom: 0 }}>Tasks: {tasks.map((t) => `${t} ${d.tasks[t]}`).join(' · ')}</p>
    </div>
  )
}
