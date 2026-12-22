import { useEffect, useState } from 'react'
import { Folder, FileText, ChevronRight, RefreshCw } from 'lucide-react'
import { api } from './api.js'
import { Head } from './common.jsx'

const KEY = 'kd-repo-path'

// Repository Explorer: browse files read-only, see the repo's shape (repo_intel) and what a file change would affect.
export default function Repo() {
  const [repo, setRepo] = useState(() => localStorage.getItem(KEY) || '')
  const [open, setOpen] = useState(repo)
  const [dirs, setDirs] = useState({})            // path -> entries
  const [file, setFile] = useState(null)
  const [impact, setImpact] = useState(null)
  const [sum, setSum] = useState(null)
  const [eps, setEps] = useState([])
  const [hot, setHot] = useState([])
  const [err, setErr] = useState('')

  async function load(path = '') {
    try { const d = await api.files({ repo: open, path }); setDirs((x) => ({ ...x, [path]: d.entries })) } catch (e) { setErr(e.message) }
  }
  useEffect(() => {
    if (!open) return
    localStorage.setItem(KEY, open)
    setDirs({}); setFile(null); setImpact(null); setErr(''); setSum(null)
    load('')
    api.intel({ repo: open, op: 'summary' }).then(setSum).catch((e) => setErr(e.message))
    api.intel({ repo: open, op: 'endpoints' }).then(setEps).catch(() => setEps([]))
    api.intel({ repo: open, op: 'hotspots' }).then(setHot).catch(() => setHot([]))
  }, [open])

  async function openFile(path) {
    setErr(''); setImpact(null)
    try {
      setFile(await api.files({ repo: open, path }))
      setImpact(await api.intel({ repo: open, op: 'impact', files: [path] }))
    } catch (e) { setErr(e.message) }
  }

  function Tree({ path, depth }) {
    const rows = dirs[path]
    if (!rows) return null
    return rows.map((e) => {
      const p = path ? `${path}/${e.name}` : e.name
      return (
        <div key={p}>
          <button className="tree-row" style={{ paddingLeft: 8 + depth * 14 }} aria-expanded={e.dir ? !!dirs[p] : undefined}
            aria-current={file?.path === p ? 'true' : undefined}
            onClick={() => (e.dir ? (dirs[p] ? setDirs((x) => { const y = { ...x }; delete y[p]; return y }) : load(p)) : openFile(p))}>
            {e.dir ? <><ChevronRight size={13} className={dirs[p] ? 'rot' : ''} /><Folder size={14} /></> : <FileText size={14} style={{ marginLeft: 13 }} />}
            <span>{e.name}</span>
          </button>
          {e.dir && dirs[p] && <Tree path={p} depth={depth + 1} />}
        </div>
      )
    })
  }

  return (
    <div className="section">
      <Head title="Repository">Look around a repository without sending it to a model: its files, its shape, and what a change to a file would affect. Read-only.</Head>
      <form className="row" style={{ marginBottom: 12 }} onSubmit={(e) => { e.preventDefault(); setOpen(repo.trim()) }}>
        <label className="field"><span>Repository folder (a git repo)</span><input value={repo} onChange={(e) => setRepo(e.target.value)} placeholder="D:\code\my-project" /></label>
        <button className="btn" style={{ alignSelf: 'flex-end' }} disabled={!repo.trim()}><RefreshCw size={14} /> Open</button>
      </form>
      {err && <p className="err" role="alert">{err}</p>}
      {sum && (
        <div className="stats" style={{ marginBottom: 12 }}>
          <div><b>{sum.files}</b><span>source files</span></div>
          <div><b>{sum.definitions}</b><span>functions and classes</span></div>
          <div><b>{sum.endpoints}</b><span>API endpoints</span></div>
          <div><b>{sum.test_files}</b><span>test files</span></div>
        </div>
      )}
      {open && (
        <div className="split">
          <div className="panel listpanel"><div className="tree">{dirs[''] ? <Tree path="" depth={0} /> : <p className="note">Loading.</p>}</div></div>
          <div className="panel">
            {!file && (
              <>
                <h3 className="panel-title">Most changed files (last 180 days)</h3>
                {hot.length ? <ul className="evidence">{hot.slice(0, 10).map((h) => <li key={h.file}><button className="link" onClick={() => openFile(h.file)}>{h.file}</button> · {h.commits} commits</li>)}</ul> : <p className="note">No git history found.</p>}
                {eps.length > 0 && <><h3 className="panel-title" style={{ marginTop: 14 }}>API endpoints</h3>
                  <ul className="evidence">{eps.slice(0, 20).map((e, i) => <li key={i}><code>{e.method} {e.path}</code> · {e.file}:{e.line}</li>)}</ul></>}
              </>
            )}
            {file && (
              <>
                <h3 className="panel-title">{file.path}</h3>
                {impact && <p className="note">Changing this file affects {impact.affected.length} other file(s){impact.tests.length ? `, covered by tests in ${impact.tests.join(', ')}` : ', and no test imports it'}.</p>}
                {file.binary ? <p className="note">Binary file, {file.size} bytes.</p> : <pre className="log code-view">{file.text}{file.truncated ? '\n… (truncated)' : ''}</pre>}
              </>
            )}
          </div>
        </div>
      )}
    </div>
  )
}
