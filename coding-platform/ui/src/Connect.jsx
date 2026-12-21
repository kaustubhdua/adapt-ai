import { useState } from 'react'
import { PlugZap } from 'lucide-react'
import { engine, testEngine } from './api.js'

// Shown when the UI is hosted (Vercel) and has no engine yet, or when the owner changes it.
// The engine runs on the owner's PC; scripts\remote.ps1 publishes it and holds the token.
export default function Connect({ onDone, onCancel }) {
  const cur = engine.get()
  const [url, setUrl] = useState(cur?.url || '')
  const [tok, setTok] = useState('')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')

  async function go(e) {
    e.preventDefault()
    const u = url.trim(), t = tok.trim() || cur?.token || ''
    if (!/^https:\/\/[^\s/]+/.test(u)) return setErr('Enter the https address that scripts\\remote.ps1 -Tunnel printed.')
    if (!t) return setErr('Paste the remote token (scripts\\remote.ps1 -CopyToken puts it on your clipboard).')
    setBusy(true); setErr('')
    try {
      await testEngine(u, t)
      engine.set(u, t)
      onDone?.()
    } catch (x) {
      setErr(`Could not connect: ${x.message}. Check the engine and tunnel are running on your PC and this site is allowed (scripts\\remote.ps1 -Origin ${location.origin}).`)
    } finally { setBusy(false) }
  }

  return (
    <div className="connect">
      <form className="panel" onSubmit={go}>
        <div className="connect-head"><PlugZap size={20} /><h2>Connect to your engine</h2></div>
        <p className="lede">This page is only the interface. The models and coding agents run on your own PC. On that PC, run these once in PowerShell from the project folder:</p>
        <ol className="steps">
          <li><code>scripts\remote.ps1 -Origin {location.origin}</code></li>
          <li><code>scripts\remote.ps1 -Tunnel</code> and copy the address it prints</li>
          <li><code>scripts\remote.ps1 -CopyToken</code> and paste it below</li>
        </ol>
        <label className="field"><span>Engine address</span>
          <input value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://something.trycloudflare.com" autoComplete="off" spellCheck="false" />
        </label>
        <label className="field" style={{ marginTop: 10 }}><span>Remote token{cur?.token ? ' (leave empty to keep the saved one)' : ''}</span>
          <input type="password" value={tok} onChange={(e) => setTok(e.target.value)} placeholder="Paste the token" autoComplete="off" />
        </label>
        {err && <p className="err" role="alert">{err}</p>}
        <div className="row" style={{ marginTop: 14, justifyContent: 'flex-end' }}>
          {onCancel && <button type="button" className="btn quiet" onClick={onCancel}>Cancel</button>}
          {cur && <button type="button" className="btn quiet" onClick={() => { engine.clear(); location.reload() }}>Forget this engine</button>}
          <button className="btn" disabled={busy}>{busy ? 'Connecting' : 'Connect'}</button>
        </div>
        <p className="note" style={{ marginTop: 12 }}>The token is kept in this browser only. Anyone with the address and the token can run agents on your PC, so do not share either.</p>
      </form>
    </div>
  )
}
