import { useEffect, useState } from 'react'
import { KeyRound, Smartphone, Trash2, ShieldCheck } from 'lucide-react'
import { api, hosted } from './api.js'
import { Head, CopyBtn } from './common.jsx'

// What is configured on this engine, with no secret values: which keys are set, remote access, devices, limits, activity.
export default function Settings() {
  const [st, setSt] = useState(null)
  const [audit, setAudit] = useState([])
  const [err, setErr] = useState('')
  const [name, setName] = useState('')
  const [fresh, setFresh] = useState(null)       // a just-created device token, shown once
  const load = () => {
    api.settings().then(setSt).catch((e) => setErr(e.message))
    api.audit().then(setAudit).catch(() => setAudit([]))
  }
  useEffect(load, [])
  async function add(e) {
    e.preventDefault(); setErr('')
    try { setFresh(await api.addDevice(name.trim())); setName(''); load() } catch (x) { setErr(x.message) }
  }
  async function revoke(n) {
    if (!window.confirm(`Revoke device ${n}? It loses access on its next request.`)) return
    try { await api.revokeDevice(n); load() } catch (x) { setErr(x.message) }
  }
  if (!st) return <div className="section"><Head title="Settings">Loading.</Head>{err && <p className="err">{err}</p>}</div>
  const keyed = st.providers.filter((p) => p.key_set || p.local || p.keyless)
  return (
    <div className="section">
      <Head title="Settings">How this engine is set up. Secret values are never shown here; keys are set as Windows environment variables with scripts\add-key.ps1.</Head>
      {err && <p className="err" role="alert">{err}</p>}
      <div className="panel">
        <h3 className="panel-title"><KeyRound size={15} /> Model providers</h3>
        <p className="note">{keyed.length} usable of {st.providers.length}. {st.local_only ? 'Local only is on.' : ''} {st.training_tiers_allowed ? 'Providers that may train on prompts are allowed.' : 'Providers that may train on prompts are skipped.'}</p>
        <div className="chips">{st.providers.map((p) => (
          <span key={p.name} className={`tag ${p.key_set || p.local || p.keyless ? 'ready' : 'nokey'}`} title={p.key_env ? `env ${p.key_env}` : ''}>
            {p.name}{p.trains_on_prompts ? ' (may train)' : ''}
          </span>
        ))}</div>
        <p className="note" style={{ marginBottom: 0 }}>GitHub token for pull requests: {st.github_token ? 'set' : 'not set (GITHUB_TOKEN)'} · Protected branches: {st.protected_branches}</p>
      </div>
      <div className="panel" style={{ marginTop: 12 }}>
        <h3 className="panel-title"><Smartphone size={15} /> Remote access</h3>
        <p className="note">{st.remote.enabled ? `On for ${st.remote.allowed_origins.join(', ')}` : 'Off. Allow a hosted site with scripts\\remote.ps1 -Origin https://<your-app>.vercel.app'} · limits {st.limits.remote_per_minute}/min, {st.limits.remote_task_starts_per_minute} task starts/min per device</p>
        <ul className="evidence">{st.remote.devices.length === 0 ? <li>No devices yet.</li> : st.remote.devices.map((d) => (
          <li key={d.name}><b>{d.name}</b> · added {d.created}{!hosted() && <button className="link" style={{ marginLeft: 8 }} onClick={() => revoke(d.name)}><Trash2 size={12} /> revoke</button>}</li>
        ))}</ul>
        {!hosted() ? (
          <form className="row" style={{ marginTop: 10 }} onSubmit={add}>
            <input style={{ maxWidth: 260 }} value={name} onChange={(e) => setName(e.target.value)} placeholder="device name, e.g. phone" aria-label="New device name" />
            <button className="btn quiet" disabled={!name.trim()}>Add device</button>
          </form>
        ) : <p className="note">Devices can only be added or revoked from the engine's own page on that PC.</p>}
        {fresh && <div className="cmd" style={{ marginTop: 10 }}><code>{fresh.token}</code><CopyBtn text={fresh.token} label="Copy token" /></div>}
        {fresh && <p className="note">Token for {fresh.name}: shown once, only its hash is kept. Paste it into that device's Connect screen.</p>}
      </div>
      <div className="panel" style={{ marginTop: 12 }}>
        <h3 className="panel-title"><ShieldCheck size={15} /> Recent activity</h3>
        {audit.length === 0 ? <p className="note">Nothing recorded yet.</p> : (
          <table><thead><tr><th>When</th><th>Who</th><th>Action</th><th>Result</th></tr></thead>
            <tbody>{audit.slice(0, 40).map((r, i) => (
              <tr key={i}><td>{new Date(r.ts * 1000).toLocaleString()}</td><td>{r.actor}{r.client && r.client !== '127.0.0.1' ? ` (${r.client})` : ''}</td><td><code>{r.action}</code></td><td>{r.status}</td></tr>
            ))}</tbody></table>
        )}
      </div>
    </div>
  )
}
