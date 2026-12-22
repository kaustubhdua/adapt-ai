import { useEffect, useRef, useState } from 'react'
import { Code2, MessageSquare, Bot, ListChecks, Network, FolderSearch, BarChart3, Send, Square, Play, RefreshCw, Cpu, Sparkles, MoreHorizontal, BotMessageSquare, History, FolderGit2, Settings as SettingsIcon, SquareTerminal } from 'lucide-react'
import SignalField, { signalBusy } from './SignalField.jsx'
import ShinyText from './reactbits/ShinyText.jsx'
import Relay from './Relay.jsx'
import Agents from './Agents.jsx'
import Skills from './Skills.jsx'
import Assistant from './Assistant.jsx'
import Tasks from './Tasks.jsx'
import Repo from './Repo.jsx'
import Settings from './Settings.jsx'
import Terminal from './Terminal.jsx'
import ModelCompat from './ModelCompat.jsx'
import { CopyBtn, Head, reduced, asList } from './common.jsx'
import { PlanLine, Chosen, Overrides, useAutoPlan } from './Auto.jsx'
import { api, hosted, engine } from './api.js'
import Connect from './Connect.jsx'
import Code from './Code.jsx'

// The first PRIMARY views are always in the rail; the rest sit under More.
const PRIMARY = 3
const VIEWS = [
  ['code', 'Code', Code2],
  ['tasks', 'History', History],
  ['providers', 'Providers', Network],
  ['chat', 'Chat', MessageSquare],
  ['agent', 'Fix a repo', Bot],
  ['queue', 'Task queue', ListChecks],
  ['assistant', 'Assistant', BotMessageSquare],
  ['repo', 'Repository', FolderGit2],
  ['terminal', 'Terminal', SquareTerminal],
  ['context', 'Search code', FolderSearch],
  ['results', 'Models', BarChart3],
  ['agents', 'Agents', Cpu],
  ['skills', 'Skills', Sparkles],
  ['settings', 'Settings', SettingsIcon],
]
// Splits a reply into text and fenced code blocks so code can be copied.
function Reply({ text, live }) {
  const parts = text.split(/```/)
  return (
    <>
      {parts.map((p, i) => {
        if (i % 2 === 0) return p.trim() ? <p key={i}>{p.replace(/^\n+|\n+$/g, '')}</p> : null
        const nl = p.indexOf('\n')
        const lang = nl > -1 ? p.slice(0, nl).trim() : ''
        const code = (nl > -1 ? p.slice(nl + 1) : p).replace(/\n$/, '')
        return (
          <div className="code" key={i}>
            <div className="bar"><span>{lang || 'code'}</span><CopyBtn text={code} /></div>
            <pre>{code}</pre>
          </div>
        )
      })}
      {live && <span className="caret" aria-hidden="true" />}
    </>
  )
}

const STARTERS = [
  'Write a Python function that merges overlapping intervals, with tests.',
  'Explain what a race condition is, with a short example.',
  'Review this function for bugs:',
]

function Chat({ gw, setActive, skills }) {
  const [skill, setSkill] = useState('auto')
  const [msgs, setMsgs] = useState([])
  const [input, setInput] = useState('')
  const [repo, setRepo] = useState('')
  const [pick, setPick] = useState(null)   // null = automatic
  const via = pick || (gw?.up ? 'gateway' : 'local')
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')
  const ctl = useRef(null)
  const end = useRef(null)
  const planSt = useAutoPlan(input, repo)
  useEffect(() => { end.current?.scrollIntoView({ block: 'end' }) }, [msgs])
  useEffect(() => { signalBusy(busy); return () => signalBusy(false) }, [busy])

  async function send() {
    const text = input.trim()
    if (!text || busy) return
    setErr(''); setInput('')
    const history = [...msgs, { role: 'user', content: text }]
    setMsgs([...history, { role: 'assistant', content: '', who: '', stats: '' }])
    setBusy(true)
    ctl.current = new AbortController()
    try {
      await api.chat({ messages: history.map(({ role, content }) => ({ role, content })), repo: repo || undefined, use_context: !!repo, via, skill }, (ev) => {
        if (ev.route?.provider) setActive(ev.route.provider)
        else if (ev.route) setActive(null)
        setMsgs((m) => {
          const copy = [...m]
          const last = { ...copy[copy.length - 1] }
          if (ev.route) last.who = ev.route.tier === 'gateway' ? ev.route.model : ev.route.model
          if (ev.auto) last.auto = ev.auto
          if (ev.delta) last.content += ev.delta
          if (ev.done && ev.tps) last.stats = `${ev.tps} tok/s`
          if (ev.error) last.content += `\n[error] ${ev.error}`
          copy[copy.length - 1] = last
          return copy
        })
      }, ctl.current.signal)
    } catch (e) {
      if (e.name !== 'AbortError') setErr(e.message)
    } finally { setBusy(false) }
  }

  const cloudOk = gw?.up
  return (
    <div className="section">
      <Head title="Chat">Ask about code. On this PC the local 7B model answers at a few tokens per second; free cloud providers answer faster when the gateway is on.</Head>
      <div className="panel chat">
        <div className="thread" aria-live="polite">
          {msgs.length === 0 && (
            <div className="starter">
              <p>Start with one of these, or write your own below.</p>
              <div className="chips">
                {STARTERS.map((t) => <button key={t} className="chip" onClick={() => setInput(t)}>{t}</button>)}
              </div>
            </div>
          )}
          {msgs.map((m, i) => m.role === 'user'
            ? <div key={i} className="turn user">{m.content}</div>
            : <div key={i} className="turn ai">
                <div className="who">{m.who ? <b>{m.who}</b> : null}{m.stats && <span>{m.stats}</span>}</div>
                <Chosen c={m.auto} />
                {m.content ? <Reply text={m.content} live={busy && i === msgs.length - 1} /> : busy && i === msgs.length - 1 ? <ShinyText text="Thinking" speed={reduced ? 0 : 3} /> : null}
              </div>)}
          <div ref={end} />
        </div>
        {err && <p className="err" role="alert">{err}</p>}
        <div className="composer">
        <textarea value={input} onChange={(e) => setInput(e.target.value)} placeholder="Ask a question or paste code. Ctrl+Enter sends." aria-label="Message"
          onKeyDown={(e) => { if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) send() }} />
        <div className="row tools">
          <div className="seg" role="group" aria-label="Where to answer">
            <button aria-pressed={via === 'local'} onClick={() => setPick('local')}>This PC only</button>
            <button aria-pressed={via === 'gateway'} onClick={() => setPick('gateway')} disabled={!cloudOk} title={cloudOk ? '' : 'Start the gateway first'}>Auto-switch providers</button>
          </div>
          <input className="ctx" style={{ flex: 1, minWidth: 180 }} value={repo} onChange={(e) => setRepo(e.target.value)} placeholder="Repo folder for context (optional, index it first)" aria-label="Repo folder" />
          {busy ? <button className="btn quiet" onClick={() => ctl.current?.abort()}><Square size={14} /> Stop</button>
                : <button className="btn" onClick={send} disabled={!input.trim()}><Send size={14} /> Send</button>}
        </div>
        </div>
        <PlanLine st={planSt} prompt={input} />
        <Overrides skills={skills} skill={skill} setSkill={setSkill} />
        {skill !== 'none' && via === 'local' && <p className="note" style={{ margin: '8px 0 0' }}>A skill adds up to about 1,500 tokens of instructions. On this PC that makes the first reply slow; Auto-switch providers is much quicker.</p>}
        {via === 'gateway' && <p className="note" style={{ margin: '8px 0 0' }}>Runs on the first free provider that is ready. When one hits its limit the next takes over by itself, and your PC is the last stop. Providers that may train on prompts are skipped.</p>}
      </div>
    </div>
  )
}

function TaskLog({ state }) {
  if (!state) return null
  const r = state.result
  return (
    <div className="result">
      <div className="note">{state.running ? <ShinyText text="Working" speed={reduced ? 0 : 3} /> : r?.ok === false ? 'Finished with a problem' : 'Finished'}</div>
      {r?.branch && (
        <>
          <p className="note" style={{ margin: 0 }}>Review the change on its own branch. Your repo was not edited directly.</p>
          {r.review && <div className="cmd"><code>{r.review}</code><CopyBtn text={r.review} label="Copy review command" /></div>}
          {r.merge && <div className="cmd"><code>{r.merge}</code><CopyBtn text={r.merge} label="Copy merge command" /></div>}
          {r.diffstat && <pre className="log" style={{ maxHeight: 120 }}>{r.diffstat}</pre>}
        </>
      )}
      <pre className="log">{state.log || 'No output yet.'}</pre>
    </div>
  )
}

function usePoll(id) {
  const [state, setState] = useState(null)
  const [err, setErr] = useState('')
  useEffect(() => {
    if (!id) return
    let stop = false
    const tick = async () => {
      try { const s = await api.task(id); if (!stop) setState(s); if (s.running && !stop) setTimeout(tick, 2000) } catch (e) { setErr(e.message) }
    }
    tick()
    return () => { stop = true }
  }, [id])
  return [state, err, setState]
}

function Agent({ gw, skills, skill, setSkill }) {
  const [agent, setAgent] = useState('auto')
  const [chosen, setChosen] = useState(null)
  const [repo, setRepo] = useState('')
  const [task, setTask] = useState('')
  const [test, setTest] = useState('')
  const [useGw, setUseGw] = useState(false)
  const [id, setId] = useState(null)
  const [state, perr, setState] = usePoll(id)
  const [err, setErr] = useState('')
  const planSt = useAutoPlan(task, repo)
  async function start() {
    setErr(''); setState(null); setChosen(null)
    try { const r = await api.startTask({ repo, prompt: task, test: test || undefined, gateway: useGw, skill, agent: agent === 'auto' ? 'auto' : undefined }); setId(r.id); setChosen(r) } catch (e) { setErr(e.message) }
  }
  return (
    <div className="section">
      <Head title="Fix a repo">Describe a change or bug. The agent works in a throwaway copy on its own branch, runs your tests, and leaves the result for you to review.</Head>
      <div className="panel">
        <div className="row">
          <label className="field"><span>Repo folder</span><input value={repo} onChange={(e) => setRepo(e.target.value)} placeholder="D:\code\my-project" /></label>
          <label className="field"><span>Test command (optional)</span><input value={test} onChange={(e) => setTest(e.target.value)} placeholder="python -m pytest -q" /></label>
        </div>
        <label className="field" style={{ marginTop: 12 }}><span>What should change?</span><textarea value={task} onChange={(e) => setTask(e.target.value)} placeholder="average() returns the wrong number for lists of ints. Fix it and keep the tests passing." /></label>
        <div className="row" style={{ marginTop: 12 }}>
          <button className="btn" onClick={start} disabled={!repo || !task || state?.running}><Play size={14} /> Run task</button>
          <label className="check"><input type="checkbox" checked={useGw} disabled={!gw?.up} onChange={(e) => setUseGw(e.target.checked)} /> Use free providers when ready</label>
        </div>
        <PlanLine st={planSt} prompt={task} />
        <Overrides skills={skills} skill={skill} setSkill={setSkill} agent={agent} setAgent={setAgent} />
        <Chosen c={chosen} />
        {useGw && <p className="note">File contents in this repo may be sent to the free providers you set up. Leave this off for private code.</p>}
        {(err || perr) && <p className="err" role="alert">{err || perr}</p>}
        <TaskLog state={state} />
      </div>
    </div>
  )
}

function Queue({ gw, skills }) {
  const [skill, setSkill] = useState('auto')
  const [agent, setAgent] = useState('auto')
  const [chosen, setChosen] = useState(null)
  const [queue, setQueue] = useState('')
  const [maxTasks, setMaxTasks] = useState(10)
  const [maxMin, setMaxMin] = useState(120)
  const [useGw, setUseGw] = useState(true)
  const [id, setId] = useState(null)
  const [state, perr, setState] = usePoll(id)
  const [err, setErr] = useState('')
  const first = (queue.split('\n').map((l) => l.trim()).find((l) => l && !l.startsWith('#')) || '').split('|').map((x) => x.trim())
  const planSt = useAutoPlan(first[1] || '', first[0])
  async function go() {
    setErr(''); setState(null); setChosen(null)
    try { const r = await api.startWork({ queue, max_tasks: maxTasks, max_minutes: maxMin, gateway: useGw && !!gw?.up, skill, agent: agent === 'auto' ? 'auto' : undefined }); setId(r.id); setChosen(r.skill !== undefined ? r : null) } catch (e) { setErr(e.message) }
  }
  return (
    <div className="section">
      <Head title="Task queue">List the jobs, set how much to do, and leave it running. When a provider hits its limit the next one takes over; when all are limited it waits for the first to reset.</Head>
      <div className="panel">
        <label className="field"><span>One task per line: repo | what to do | test command (optional)</span>
          <textarea style={{ minHeight: 130, fontFamily: 'var(--code)', fontSize: 13 }} value={queue} onChange={(e) => setQueue(e.target.value)}
            placeholder={'D:\\code\\shop | Add input validation to checkout() | python -m pytest -q\nD:\\code\\api | Write unit tests for the parser'} /></label>
        <div className="row" style={{ marginTop: 12 }}>
          <label className="field" style={{ maxWidth: 150, minWidth: 120 }}><span>Stop after tasks</span><input type="number" min="1" value={maxTasks} onChange={(e) => setMaxTasks(e.target.value)} /></label>
          <label className="field" style={{ maxWidth: 150, minWidth: 120 }}><span>Stop after minutes</span><input type="number" min="1" value={maxMin} onChange={(e) => setMaxMin(e.target.value)} /></label>
          <label className="check" style={{ alignSelf: 'flex-end', paddingBottom: 10 }}><input type="checkbox" checked={useGw && !!gw?.up} disabled={!gw?.up} onChange={(e) => setUseGw(e.target.checked)} /> Rotate free providers</label>
        </div>
        <PlanLine st={planSt} prompt={first[1] || ''} />
        <Overrides skills={skills} skill={skill} setSkill={setSkill} agent={agent} setAgent={setAgent} />
        <Chosen c={chosen} />
        <div className="row" style={{ marginTop: 12 }}>
          <button className="btn" onClick={go} disabled={!queue.trim() || state?.running}><Play size={14} /> Start queue</button>
          <span className="note">{gw?.up ? 'Gateway is on.' : 'Gateway is off, so tasks run on the local model only.'}</span>
        </div>
        {(err || perr) && <p className="err" role="alert">{err || perr}</p>}
        <TaskLog state={state} />
      </div>
    </div>
  )
}

const KEYS = {
  cerebras: 'CEREBRAS_API_KEY', groq: 'GROQ_API_KEY', sambanova: 'SAMBANOVA_API_KEY', nvidia: 'NVIDIA_API_KEY',
  'openrouter-free': 'OPENROUTER_API_KEY', cloudflare: 'CLOUDFLARE_API_TOKEN', mistral: 'MISTRAL_API_KEY', gemini: 'GEMINI_API_KEY',
}

function Providers({ gw }) {
  const rows = gw?.providers || []
  return (
    <div className="section">
      <Head title="Providers">Every free provider the gateway can use, in the order it tries them. A provider without a key is skipped. Keys live in your Windows environment variables, never in files or git.</Head>
      {!gw?.up && <p className="note">The gateway is off. Run <code>scripts\ai.ps1 gateway</code>, then reopen this page.</p>}
      {rows.length > 0 && (
        <div className="panel" style={{ overflowX: 'auto' }}>
          <table>
            <thead><tr><th>Provider</th><th>State</th><th>Used today</th><th>Privacy</th><th>Add key</th></tr></thead>
            <tbody>
              {rows.map((r) => {
                const env = KEYS[r.name]
                const cmd = env ? `[Environment]::SetEnvironmentVariable('${env}','PASTE_KEY_HERE','User')` : ''
                return (
                  <tr key={r.name}>
                    <td>{r.name}</td>
                    <td><span className={`tag ${r.state === 'no key' ? 'nokey' : r.state}`}>{r.state === 'cooling' ? `resets in ${r.retry_in_s}s` : r.state}</span></td>
                    <td>{r.today}</td>
                    <td>{r.local ? 'stays on this PC' : r.trains_on_prompts ? 'may train on prompts, skipped by default' : 'not flagged as training (check docs\\PROVIDERS.md)'}</td>
                    <td>{r.local ? '' : r.state === 'no key' && cmd ? <CopyBtn text={cmd} label="Copy command" /> : r.state === 'no key' ? 'see docs\\PROVIDERS.md' : 'set'}</td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}
      <p className="note" style={{ marginTop: 12 }}>After setting a key, restart the gateway with <code>scripts\stop.ps1</code> then <code>scripts\ai.ps1 gateway</code>. Paste your own key where it says PASTE_KEY_HERE, in a PowerShell window.</p>
    </div>
  )
}

function Context() {
  const [repo, setRepo] = useState('')
  const [q, setQ] = useState('')
  const [hits, setHits] = useState(null)
  const [msg, setMsg] = useState('')
  const [busy, setBusy] = useState(false)
  async function run(fn) { setBusy(true); setMsg(''); try { await fn() } catch (e) { setMsg(e.message) } finally { setBusy(false) } }
  return (
    <div className="section">
      <Head title="Search code">Find code by meaning without spending any tokens. Index a repo once, then search it. This uses a local embedding model and stays on your PC.</Head>
      <div className="panel">
        <div className="row">
          <label className="field"><span>Repo folder</span><input value={repo} onChange={(e) => setRepo(e.target.value)} placeholder="D:\code\my-project" /></label>
          <button className="btn quiet" style={{ alignSelf: 'flex-end' }} disabled={busy || !repo} onClick={() => run(async () => { const r = await api.index(repo); setMsg(r.files != null ? `Indexed ${r.files} files.` : 'Indexed.') })}><RefreshCw size={14} /> Index repo</button>
        </div>
        <div className="row" style={{ marginTop: 12 }}>
          <label className="field"><span>What are you looking for?</span><input value={q} onChange={(e) => setQ(e.target.value)} placeholder="where do we validate the login token" /></label>
          <button className="btn" style={{ alignSelf: 'flex-end' }} disabled={busy || !repo || !q} onClick={() => run(async () => { const r = await api.search(repo, q); setHits(Array.isArray(r) ? r : []) })}>Search</button>
        </div>
        {msg && <p className="err" role="status">{msg}</p>}
        {hits && hits.length === 0 && <p className="note">No matches. Index the repo first if you have not.</p>}
        {(hits || []).map((h, i) => (
          <div key={i} className="hit"><code>{h.file}:{h.line}</code> <span className="note">match {Number(h.score).toFixed(2)}</span><pre className="log" style={{ maxHeight: 120 }}>{h.snippet}</pre></div>
        ))}
      </div>
    </div>
  )
}

function Results({ status }) {
  const [res, setRes] = useState(null)
  useEffect(() => { api.results().then(setRes).catch(() => setRes({ eval: [], bench: [] })) }, [])
  const best = res?.eval?.length ? res.eval.reduce((a, b) => (b.pass_final / b.n > a.pass_final / a.n ? b : a)) : null
  return (
    <div className="section">
      <Head title="Models">What is installed and how each model scored on the private 18-task test. Measured on this laptop with other apps open, so speeds are lower bounds.</Head>
      {best && (
        <div className="stats">
          <div><b>{best.pass_final}/{best.n}</b><span>best pass rate ({best.model})</span></div>
          <div><b>{best.median_decode_tps}</b><span>tokens per second, same run</span></div>
          <div><b>{Math.round(best.avg_task_s)} s</b><span>average per task</span></div>
        </div>
      )}
      <ModelCompat />
      <div className="panel" style={{ overflowX: 'auto', marginTop: 12 }}>
        <table>
          <thead><tr><th>Installed model</th><th>Size</th><th>Used for</th></tr></thead>
          <tbody>
            {(status?.models || []).map((m) => (
              <tr key={m.name}><td>{m.name}</td><td>{m.gb} GB</td><td>{Object.entries(status?.roles || {}).filter(([, r]) => r.model === m.name).map(([k]) => k).join(', ') || 'not assigned'}</td></tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="panel" style={{ overflowX: 'auto', marginTop: 12 }}>
        {!res ? <p className="note">Loading.</p> : res.eval.length === 0 ? <p className="note">No results yet. Run <code>scripts\ai.ps1 eval</code>.</p> : (
          <table>
            <thead><tr><th>Model</th><th>Passed</th><th>Tokens/s</th><th>Seconds per task</th></tr></thead>
            <tbody>{res.eval.map((e, i) => <tr key={i}><td>{e.model}{e.repair ? `, ${e.repair} repair tries` : ''}</td><td>{e.pass_final}/{e.n}</td><td>{e.median_decode_tps}</td><td>{e.avg_task_s}</td></tr>)}</tbody>
          </table>
        )}
      </div>
    </div>
  )
}

export default function App() {
  const [view, setView] = useState('code')
  const [tools, setTools] = useState(false)
  const [status, setStatus] = useState(null)
  const [gw, setGw] = useState(null)
  const [active, setActive] = useState(null)
  const [skills, setSkills] = useState([])
  const [taskSkill, setTaskSkill] = useState('auto')
  const [fx, setFx] = useState(!reduced)
  const [more, setMore] = useState(false)
  const go = (k) => { setView(k); setMore(false) }
  const [connected, setConnected] = useState(engine.ready())
  const [connecting, setConnecting] = useState(false)

  useEffect(() => {
    if (!connected) return
    const load = () => {
      api.status().then(setStatus).catch(() => setStatus(null))
      api.gateway().then(setGw).catch(() => setGw({ up: false }))
    }
    api.skills().then((d) => setSkills(asList(d, 'skills'))).catch(() => setSkills([]))
    load(); const t = setInterval(load, 5000); return () => clearInterval(t)
  }, [connected])

  if (!connected || connecting) return (
    <>
      <SignalField still={!fx || reduced} />
      <div className="grain" aria-hidden="true" />
      <Connect onDone={() => { setConnecting(false); setConnected(true); location.reload() }} onCancel={connected ? () => setConnecting(false) : null} />
    </>
  )

  const ollama = !!status?.ollama
  const extraOn = VIEWS.findIndex(([k]) => k === view) >= PRIMARY
  return (
    <>
      <SignalField still={!fx || reduced} />
      <div className="grain" aria-hidden="true" />
      <div className="shell">
        <aside className="rail">
          <div className="brand"><span className="mark" aria-hidden="true" /><div><h1>Code Relay</h1><p>Local coding desk</p></div></div>
          <nav aria-label="Sections">
            {VIEWS.slice(0, PRIMARY).map(([k, label, Icon]) => (
              <button key={k} onClick={() => go(k)} aria-current={view === k ? 'page' : undefined}><Icon size={16} />{label}</button>
            ))}
            <button className="tools-btn" onClick={() => setTools(!tools)} aria-expanded={tools || extraOn}><MoreHorizontal size={16} />{tools || extraOn ? 'Fewer tools' : 'More tools'}</button>
            {(tools || extraOn) && VIEWS.slice(PRIMARY).map(([k, label, Icon]) => (
              <button key={k} className="sec-extra" onClick={() => go(k)} aria-current={view === k ? 'page' : undefined}><Icon size={16} />{label}</button>
            ))}
            <button className="more-btn" onClick={() => setMore(!more)} aria-expanded={more} aria-haspopup="true" aria-current={extraOn ? 'page' : undefined}><MoreHorizontal size={16} />More</button>
          </nav>
          <div className="foot">
            <span className="stat"><span className={`dot ${status === null ? '' : ollama ? 'ok' : 'bad'}`} />{status === null ? 'Checking local model' : ollama ? `Local model ready (${status?.models?.length ?? 0})` : 'Ollama is not running'}</span>
            <span className="stat"><span className={`dot ${gw?.up ? 'ok' : ''}`} />{gw === null ? 'Checking gateway' : gw?.up ? 'Gateway on' : 'Gateway off'}</span>
            {hosted() && <button className="link" onClick={() => setConnecting(true)}>Engine: {new URL(engine.get()?.url || location.href).host}</button>}
            <button className="link" onClick={() => setFx(!fx)} aria-pressed={fx}>Motion {fx ? 'on' : 'off'}</button>
          </div>
        </aside>
        <div className={`more-menu${more ? ' open' : ''}`} role="menu" aria-label="More sections">
          {VIEWS.slice(PRIMARY).map(([k, label, Icon]) => (
            <button key={k} role="menuitem" tabIndex={more ? 0 : -1} onClick={() => go(k)} aria-current={view === k ? 'page' : undefined}><Icon size={16} />{label}</button>
          ))}
        </div>
        <main className={view === 'code' ? 'main-code' : undefined}>
          {view !== 'code' && <Relay gw={gw} active={active} />}
          <div className="view" key={view}>
          {view === 'code' && <Code gw={gw} onHistory={() => go('tasks')} />}
          {view === 'chat' && <Chat gw={gw} setActive={setActive} skills={skills} />}
          {view === 'agent' && <Agent gw={gw} skills={skills} skill={taskSkill} setSkill={setTaskSkill} />}
          {view === 'queue' && <Queue gw={gw} skills={skills} />}
          {view === 'providers' && <Providers gw={gw} />}
          {view === 'context' && <Context />}
          {view === 'results' && <Results status={status} />}
          {view === 'assistant' && <Assistant />}
          {view === 'tasks' && <Tasks />}
          {view === 'repo' && <Repo />}
          {view === 'terminal' && <Terminal />}
          {view === 'settings' && <Settings />}
          {view === 'agents' && <Agents />}
          {view === 'skills' && <Skills onUse={(id) => { setTaskSkill(id); setView('agent') }} />}
          </div>
        </main>
      </div>
    </>
  )
}
