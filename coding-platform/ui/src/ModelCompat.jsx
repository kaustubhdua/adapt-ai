import { useEffect, useState } from 'react'
import { api } from './api.js'

// Which providers are usable here and what each probed model was measured to do (tools/model_registry.py).
// A model with no probe shows no verdict: nothing is assumed from its name.
export default function ModelCompat() {
  const [d, setD] = useState(null)
  const [err, setErr] = useState('')
  useEffect(() => { api.models().then(setD).catch((e) => setErr(e.message)) }, [])
  if (err) return <div className="panel" style={{ marginTop: 12 }}><p className="err" style={{ margin: 0 }}>Could not load providers: {err}</p></div>
  if (!d) return <div className="panel" style={{ marginTop: 12 }}><p className="note" style={{ margin: 0 }}>Loading providers.</p></div>
  const usable = d.providers.filter((p) => p.usable)
  return (
    <>
      <div className="panel" style={{ overflowX: 'auto', marginTop: 12 }}>
        <h3 className="panel-title">Measured model compatibility</h3>
        {d.probes.length === 0 ? <p className="note">No model has been probed yet. Run <code>python tools\model_registry.py probe local-ollama:qwen2.5-coder:7b</code>.</p> : (
          <table>
            <thead><tr><th>Model</th><th>Verdict</th><th>Tool calls</th><th>Reply time</th><th>Probed</th></tr></thead>
            <tbody>{d.probes.map((r) => (
              <tr key={r.target}><td>{r.target}</td><td>{r.verdict}</td><td>{r.tool_calls?.mode || '-'}</td>
                <td>{r.inference?.seconds != null ? `${r.inference.seconds}s` : '-'}</td><td>{r.date}</td></tr>
            ))}</tbody>
          </table>
        )}
      </div>
      <div className="panel" style={{ marginTop: 12 }}>
        <h3 className="panel-title">Providers usable now ({usable.length} of {d.providers.length})</h3>
        <ul className="evidence">
          {usable.map((p) => <li key={p.provider}><b>{p.provider}</b>{p.trains_on_prompts ? ' (may train on prompts, skipped by default)' : ''}: {(p.models || []).length} models{p.preferred ? `, prefers ${p.preferred}` : ''}</li>)}
        </ul>
        <p className="note" style={{ marginBottom: 0 }}>The rest need a key: <code>scripts\add-key.ps1</code>.</p>
      </div>
    </>
  )
}
