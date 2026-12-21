import { useEffect, useLayoutEffect, useRef, useState } from 'react'

// The relay strip: every provider the gateway can hand work to, in the order it tries them.
// ready = can take work, cooling = rate-limited (ring counts down), no key = skipped. The amber marker shows who answered last.
const C = 2 * Math.PI * 16

const ago = (s) => (s < 90 ? `${Math.max(0, Math.round(s))}s` : s < 5400 ? `${Math.round(s / 60)}m` : `${Math.round(s / 3600)}h`)

export default function Relay({ gw, active }) {
  const [now, setNow] = useState(Date.now())
  const fetched = useRef(Date.now())
  const peak = useRef({})
  const nodes = useRef({})
  const track = useRef(null)
  const [x, setX] = useState(null)

  useEffect(() => { fetched.current = Date.now(); setNow(Date.now()) }, [gw])
  useEffect(() => { const t = setInterval(() => setNow(Date.now()), 1000); return () => clearInterval(t) }, [])

  const rows = gw?.up ? gw.providers : [{ name: 'local-ollama', state: 'ready', local: true, retry_in_s: 0, today: 0, trains_on_prompts: false }]

  useLayoutEffect(() => {
    const el = nodes.current[active]
    if (el && track.current) setX(el.offsetLeft + el.offsetWidth / 2 - 6)
    else setX(null)
  }, [active, gw, rows.length])

  const ready = rows.filter((r) => r.state === 'ready').length
  const cooling = rows.filter((r) => r.state === 'cooling').length

  if (!gw?.up) return (
    <section className="relay compact" aria-label="Provider relay">
      <span className="live"><span className="dot ok" />Local model on this PC</span>
      <span className="note">{gw === null ? 'Checking the gateway' : <>Start the gateway with <code>scripts\ai.ps1 gateway</code> to hand work to free cloud providers when one hits its limit.</>}</span>
    </section>
  )

  return (
    <section className="relay" aria-label="Provider relay">
      <h3>
        <span><b>Provider relay</b> {gw?.up ? `${ready} ready, ${cooling} cooling` : 'gateway off, local model only'}</span>
        {gw?.up && <span>{gw.usage_today?.requests ?? 0} requests today</span>}
      </h3>
      <div className="track" ref={track} role="list">
        {x !== null && <span className="baton" style={{ transform: `translateX(${x}px)` }} aria-hidden="true" />}
        {rows.map((r, i) => {
          const left = r.state === 'cooling' ? Math.max(0, r.retry_in_s - Math.floor((now - fetched.current) / 1000)) : 0
          peak.current[r.name] = Math.max(peak.current[r.name] || 0, left)
          const frac = r.state === 'cooling' && peak.current[r.name] ? left / peak.current[r.name] : 0
          const cls = r.state === 'no key' ? 'nokey' : left > 0 ? 'cooling' : r.state === 'cooling' ? 'ready' : r.state
          const label = r.state === 'no key' ? 'no key' : left > 0 ? (left > 99 ? `${Math.ceil(left / 60)}m` : `${left}s`) : r.local ? 'this PC' : 'ready'
          return (
            <div key={r.name} role="listitem" ref={(el) => { nodes.current[r.name] = el }} style={{ '--i': i }}
              className={`node ${cls} ${active === r.name ? 'active' : ''}`}
              title={`${r.name}: ${label}${r.last ? ' (' + r.last + ')' : ''}${r.trains_on_prompts ? ' - may train on your prompts, skipped unless allowed' : ''}`}
              aria-label={`${r.name}, ${label}`}>
              <div className="ring">
                {cls === 'cooling' && (
                  <svg viewBox="0 0 38 38" aria-hidden="true">
                    <circle className="bg-c" cx="19" cy="19" r="16" />
                    <circle className="fg-c" cx="19" cy="19" r="16" strokeDasharray={C} strokeDashoffset={C * (1 - frac)} />
                  </svg>
                )}
                {r.local ? 'PC' : r.today || ''}
              </div>
              <div className="name">{r.name.replace('-free', '')}</div>
              <div className="sub">{r.trains_on_prompts ? <span className="may">may train</span> : label}</div>
            </div>
          )
        })}
      </div>
      {gw?.up && gw.events?.length > 0 && (
        <ul className="feed" aria-label="Recent switches">
          {gw.events.slice(-4).reverse().map((e, i) => (
            <li key={e.t + e.text} style={i === 0 ? { color: 'var(--text)' } : undefined}>{ago(gw.now - e.t)} ago: {e.text}</li>
          ))}
        </ul>
      )}
      {!gw?.up && <p className="empty note">Start the gateway with <code>scripts\ai.ps1 gateway</code> to rotate free cloud providers when one hits its limit.</p>}
    </section>
  )
}
