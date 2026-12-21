import { useEffect, useMemo, useRef, useState } from 'react'
import { Search, ArrowRight } from 'lucide-react'
import { api } from './api.js'
import { CopyBtn, Head, useDebounced, asList } from './common.jsx'

const CAP = 500   // /api/skills returns at most this many rows per request, so search and category run on the server

const ROW = 68        // fixed row height keeps the windowing maths trivial
const OVERSCAN = 6
const skillId = (s) => s.id ?? s.name
const domId = (id) => 'sk-' + String(id).replace(/\s+/g, '_')

export default function Skills({ onUse }) {
  const [text, setText] = useState('')
  const q = useDebounced(text, 250).trim()
  const [cat, setCat] = useState('')
  const [list, setList] = useState([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [known, setKnown] = useState([])          // categories seen so far, so chips survive a filtered response
  const [codingOnly, setCodingOnly] = useState(true)
  const [sel, setSel] = useState(null)             // selected id
  const [detail, setDetail] = useState({})         // id -> {state, data|err}
  const [top, setTop] = useState(0)
  const box = useRef(null)
  const [h, setH] = useState(460)

  useEffect(() => {
    let live = true
    setLoading(true)
    api.skillsList({ q, category: cat }).then((d) => {
      if (!live) return
      const rows = asList(d, 'skills')
      setList(rows); setError('')
      setKnown((k) => [...new Set([...k, ...rows.map((s) => s.category || 'other')])].sort())
    }).catch((e) => live && setError(e.message)).finally(() => live && setLoading(false))
    return () => { live = false }
  }, [q, cat])

  const hasFlag = useMemo(() => list.some((s) => 'coding_relevant' in s), [list])
  const rows = useMemo(() => (codingOnly && hasFlag ? list.filter((s) => s.coding_relevant) : list), [list, codingOnly, hasFlag])
  const capped = list.length >= CAP

  useEffect(() => { if (box.current) { box.current.scrollTop = 0; setTop(0) } }, [list, codingOnly])
  useEffect(() => {
    const el = box.current
    if (!el || typeof ResizeObserver === 'undefined') return
    const ro = new ResizeObserver(() => setH(el.clientHeight || 460))
    ro.observe(el); setH(el.clientHeight || 460)
    return () => ro.disconnect()
  }, [])

  const selIdx = rows.findIndex((s) => skillId(s) === sel)
  const picked = selIdx >= 0 ? rows[selIdx] : null

  useEffect(() => {
    if (!picked) return
    const id = skillId(picked)
    if (detail[id]) return
    let live = true
    setDetail((d) => ({ ...d, [id]: { state: 'loading' } }))
    api.skill(id)
      .then((data) => live && setDetail((d) => ({ ...d, [id]: { state: 'ok', data } })))
      .catch((e) => live && setDetail((d) => ({ ...d, [id]: { state: 'err', err: e.message } })))
    return () => { live = false }
  }, [sel]) // eslint-disable-line react-hooks/exhaustive-deps

  function move(i) {
    const n = Math.max(0, Math.min(rows.length - 1, i))
    if (!rows[n]) return
    setSel(skillId(rows[n]))
    const el = box.current
    if (el) {
      if (n * ROW < el.scrollTop) el.scrollTop = n * ROW
      else if ((n + 1) * ROW > el.scrollTop + el.clientHeight) el.scrollTop = (n + 1) * ROW - el.clientHeight
    }
  }
  function onKey(e) {
    const i = selIdx < 0 ? -1 : selIdx
    if (e.key === 'ArrowDown') { e.preventDefault(); move(i + 1) }
    else if (e.key === 'ArrowUp') { e.preventDefault(); move(i < 0 ? 0 : i - 1) }
    else if (e.key === 'Home') { e.preventDefault(); move(0) }
    else if (e.key === 'End') { e.preventDefault(); move(rows.length - 1) }
    else if (e.key === 'PageDown') { e.preventDefault(); move(i + Math.floor(h / ROW)) }
    else if (e.key === 'PageUp') { e.preventDefault(); move(i - Math.floor(h / ROW)) }
  }

  const first = Math.max(0, Math.floor(top / ROW) - OVERSCAN)
  const last = Math.min(rows.length, Math.ceil((top + h) / ROW) + OVERSCAN)
  const d = picked ? detail[skillId(picked)] : null
  const prompt = d?.data ? (d.data.prompt ?? d.data.trimmed_prompt ?? d.data.text ?? '') : ''

  return (
    <div className="section">
      <Head title="Skills">Reusable instructions any model can follow. Pick one, read what it adds, and attach it to a task.</Head>
      {error && (
        <div className="panel" role="alert">
          <p className="err" style={{ margin: 0 }}>Could not load skills: {error}</p>
          <p className="note" style={{ marginBottom: 0 }}>Run <code>scripts\ai.ps1 skills</code> to list them in PowerShell.</p>
        </div>
      )}
      {!error && loading && list.length === 0 && <p className="note" role="status">Loading.</p>}
      {!error && (loading ? list.length > 0 : true) && (
        <>
          <div className="row">
            <label className="field" style={{ minWidth: 220 }}>
              <span>Search skills</span>
              <span className="searchbox"><Search size={14} aria-hidden="true" /><input type="search" value={text} onChange={(e) => setText(e.target.value)} placeholder="review, migration, sql..." /></span>
            </label>
            {hasFlag
              ? <label className="check" style={{ alignSelf: 'flex-end', paddingBottom: 10 }}><input type="checkbox" checked={codingOnly} onChange={(e) => setCodingOnly(e.target.checked)} /> Coding relevant only</label>
              : <span className="note" style={{ alignSelf: 'flex-end', paddingBottom: 10 }}>The server did not say which skills are coding related, so all are shown.</span>}
          </div>
          <div className="chips" role="group" aria-label="Category">
            <button className="chip" aria-pressed={!cat} onClick={() => setCat('')}>All</button>
            {known.map((c) => <button key={c} className="chip" aria-pressed={cat === c} onClick={() => setCat(cat === c ? '' : c)}>{c}</button>)}
          </div>
          <p className="note" role="status" style={{ margin: '4px 0 8px' }}>{loading ? 'Searching.' : `${rows.length} shown`}{capped && !loading ? ` (the server sends at most ${CAP} per search, so narrow it with a word or a category to see the rest)` : ''}</p>
          <div className="split">
            <div className="panel listpanel">
              {rows.length === 0 && <p className="note" style={{ margin: 0 }}>{list.length === 0 ? 'No skills match this search.' : 'No coding-relevant skills match. Turn off the coding filter to see the others.'}</p>}
              <div className="vlist" ref={box} role="listbox" aria-label="Skills" tabIndex={rows.length ? 0 : -1}
                aria-activedescendant={picked ? domId(skillId(picked)) : undefined}
                onKeyDown={onKey} onScroll={(e) => setTop(e.currentTarget.scrollTop)} style={rows.length ? undefined : { display: 'none' }}>
                <div style={{ height: rows.length * ROW, position: 'relative' }}>
                  {rows.slice(first, last).map((s, k) => {
                    const id = skillId(s)
                    return (
                      <div key={id} id={domId(id)} role="option" aria-selected={id === sel} className="vrow"
                        style={{ top: (first + k) * ROW, height: ROW }} onClick={() => { setSel(id); box.current?.focus() }}>
                        <b>{s.name}</b>
                        <span className="desc">{s.description || 'No description.'}</span>
                        <span className="meta">{[s.plugin, s.category].filter(Boolean).join(' · ')}</span>
                      </div>
                    )
                  })}
                </div>
              </div>
            </div>
            <div className="panel detail" aria-live="polite">
              {!picked && <p className="note" style={{ margin: 0 }}>Select a skill to read it. Use the arrow keys in the list.</p>}
              {picked && (
                <>
                  <h3>{picked.name}</h3>
                  <p className="note" style={{ margin: '0 0 8px' }}>{[picked.plugin, picked.category, picked.coding_relevant === false ? 'not coding related' : null].filter(Boolean).join(' · ')}</p>
                  {picked.description && <p style={{ margin: '0 0 10px' }}>{picked.description}</p>}
                  <div className="row" style={{ marginBottom: 8 }}>
                    <button className="btn" onClick={() => onUse(skillId(picked), picked.name)}>Use with task <ArrowRight size={14} /></button>
                    {prompt && <CopyBtn text={prompt} label="Copy prompt" />}
                  </div>
                  {d?.state === 'loading' && <p className="note" role="status">Loading prompt.</p>}
                  {d?.state === 'err' && <p className="err" role="alert">Could not load this skill: {d.err}</p>}
                  {d?.state === 'ok' && (prompt ? <pre className="log">{prompt}</pre> : <p className="note">The server sent no prompt text for this skill.</p>)}
                </>
              )}
            </div>
          </div>
        </>
      )}
    </div>
  )
}
