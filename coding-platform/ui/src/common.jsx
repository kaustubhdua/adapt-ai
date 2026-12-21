import { useEffect, useState } from 'react'
import { Copy, Check } from 'lucide-react'

export const reduced = typeof window !== 'undefined' && window.matchMedia?.('(prefers-reduced-motion: reduce)').matches

async function writeClipboard(text) {
  try { await navigator.clipboard.writeText(text); return true } catch { /* fall through to the legacy path */ }
  const t = document.createElement('textarea')
  t.value = text; t.style.position = 'fixed'; t.style.opacity = '0'
  document.body.appendChild(t); t.select()
  let ok = false
  try { ok = document.execCommand('copy') } catch { ok = false }
  t.remove()
  return ok
}

export function CopyBtn({ text, label = 'Copy' }) {
  const [state, setState] = useState('')   // '', 'ok', 'fail'
  async function go() {
    setState((await writeClipboard(text)) ? 'ok' : 'fail')
    setTimeout(() => setState(''), 1600)
  }
  return (
    <button className="copy" onClick={go} aria-label={label}>
      {state === 'ok' ? <Check size={13} /> : <Copy size={13} />} {state === 'ok' ? 'Copied' : state === 'fail' ? 'Copy failed' : label}
    </button>
  )
}

export function Head({ title, children }) {
  return (<div><h2>{title}</h2><p className="lede">{children}</p></div>)
}

export function useDebounced(value, ms = 200) {
  const [v, setV] = useState(value)
  useEffect(() => { const t = setTimeout(() => setV(value), ms); return () => clearTimeout(t) }, [value, ms])
  return v
}

// Endpoints may return a bare array or a wrapper object; accept both.
export function asList(data, key) {
  if (Array.isArray(data)) return data
  if (data && Array.isArray(data[key])) return data[key]
  return []
}
