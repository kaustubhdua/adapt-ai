import { useEffect, useRef, useState } from 'react'
import { Send, Trash2 } from 'lucide-react'
import ShinyText from './reactbits/ShinyText.jsx'
import { Head, reduced, CopyBtn } from './common.jsx'
import { api } from './api.js'
import { signalBusy } from './SignalField.jsx'

const KEY = 'kd-assistant-thread'

// One-to-one conversation with OpenJarvis (runs on this PC through Ollama, with its own long-term memory).
export default function Assistant() {
  const [msgs, setMsgs] = useState(() => { try { return JSON.parse(localStorage.getItem(KEY)) || [] } catch { return [] } })
  const [input, setInput] = useState('')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')
  const [st, setSt] = useState(null)
  const end = useRef(null)

  useEffect(() => { api.assistantStatus().then(setSt).catch(() => setSt(null)) }, [busy])
  useEffect(() => { signalBusy(busy); return () => signalBusy(false) }, [busy])
  useEffect(() => { localStorage.setItem(KEY, JSON.stringify(msgs.slice(-40))); end.current?.scrollIntoView({ block: 'end' }) }, [msgs])

  async function send() {
    const text = input.trim()
    if (!text || busy) return
    const next = [...msgs, { role: 'user', content: text }]
    setMsgs(next); setInput(''); setErr(''); setBusy(true)
    try {
      const r = await api.assistant({ messages: next.map(({ role, content }) => ({ role, content })) })
      setMsgs([...next, { role: 'assistant', content: r.reply || '(empty reply)', stats: `${r.model} · ${r.seconds}s` }])
    } catch (e) {
      setErr(`${e.message}. The first message starts OpenJarvis, which can take a minute on this PC.`)
    } finally { setBusy(false) }
  }

  const state = !st ? 'checking (restart the UI server if this stays)' : !st.installed ? 'not installed' : st.running ? 'running' : 'starts on your first message'
  return (
    <div className="section">
      <Head title="Assistant">A one-to-one conversation with OpenJarvis on your own PC. It remembers durable facts between chats. For code changes in a repo use Fix a repo.</Head>
      <div className="panel">
        <div className="row" style={{ justifyContent: 'space-between', marginBottom: 8 }}>
          <span className="note">OpenJarvis: {state}</span>
          <button className="btn quiet" onClick={() => setMsgs([])} disabled={busy || !msgs.length}><Trash2 size={14} /> Clear conversation</button>
        </div>
        <div className="thread" aria-live="polite">
          {msgs.length === 0 && <p className="note">Talk to it like a person: plan your day, think a problem through, or ask what it remembers about your projects.</p>}
          {msgs.map((m, i) => m.role === 'user'
            ? <div key={i} className="turn user">{m.content}</div>
            : <div key={i} className="turn ai">
                <div className="who"><b>Jarvis</b>{m.stats && <span>{m.stats}</span>}<CopyBtn text={m.content} /></div>
                <div style={{ whiteSpace: 'pre-wrap' }}>{m.content}</div>
              </div>)}
          {busy && <div className="turn ai"><ShinyText text="Thinking" speed={reduced ? 0 : 3} /></div>}
          <div ref={end} />
        </div>
        {err && <p className="err" role="alert">{err}</p>}
        <textarea value={input} onChange={(e) => setInput(e.target.value)} placeholder="Say something" aria-label="Message to the assistant"
          onKeyDown={(e) => { if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) send() }} />
        <div className="row" style={{ marginTop: 10, justifyContent: 'flex-end' }}>
          <span className="note" style={{ flex: 1 }}>Ctrl+Enter to send. Answers come from the local model, so expect a short wait.</span>
          <button className="btn" onClick={send} disabled={busy || !input.trim()}><Send size={14} /> Send</button>
        </div>
      </div>
    </div>
  )
}
