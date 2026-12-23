// Where the engine is. Served by the local engine: same origin, token injected into the page.
// Hosted (Vercel): the page has no token, so the owner connects once with the tunnel address and the remote token.
const ENGINE_KEY = 'kd-engine'
const metaToken = () => document.querySelector('meta[name="ai-token"]')?.content || ''
export const hosted = () => !metaToken() || metaToken() === '__AI_TOKEN__'
export const engine = {
  get() { try { return JSON.parse(localStorage.getItem(ENGINE_KEY)) || null } catch { return null } },
  set(url, token) { localStorage.setItem(ENGINE_KEY, JSON.stringify({ url: url.replace(/\/+$/, ''), token })) },
  clear() { localStorage.removeItem(ENGINE_KEY) },
  ready() { return !hosted() || !!(this.get()?.url && this.get()?.token) },
}
const base = () => (hosted() ? engine.get()?.url || '' : '')
const token = () => (hosted() ? engine.get()?.token || '' : metaToken())
const headers = { 'Content-Type': 'application/json' }
const h = () => ({ ...headers, 'X-AI-Token': token() })
export async function testEngine(url, tok) {
  const r = await fetch(url.replace(/\/+$/, '') + '/api/status', { headers: { 'X-AI-Token': tok } })
  if (r.status === 401) throw new Error('the engine refused the token')
  if (!r.ok) throw new Error(`the engine answered HTTP ${r.status}`)
  return r.json()
}

async function json(res) {
  const data = await res.json().catch(() => ({}))
  if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`)
  return data
}

export const api = {
  status: () => fetch(base() + '/api/status', { headers: h() }).then(json),
  results: () => fetch(base() + '/api/results', { headers: h() }).then(json),
  search: (repo, q) => fetch(base() + '/api/search', { method: 'POST', headers: h(), body: JSON.stringify({ repo, q }) }).then(json),
  index: (repo) => fetch(base() + '/api/index', { method: 'POST', headers: h(), body: JSON.stringify({ repo }) }).then(json),
  skills: () => fetch(base() + '/api/skills', { headers: h() }).then(json),
  skillsList: ({ q, category }) => fetch(base() + '/api/skills?' + new URLSearchParams({ ...(q ? { q } : {}), ...(category ? { category } : {}) }), { headers: h() }).then(json),
  plan: (body) => fetch(base() + '/api/auto/plan', { method: 'POST', headers: h(), body: JSON.stringify(body) }).then(json),
  mcp: () => fetch(base() + '/api/mcp', { headers: h() }).then(json),
  agents: () => fetch(base() + '/api/agents', { headers: h() }).then(json),
  files: (body) => fetch(base() + '/api/files', { method: 'POST', headers: h(), body: JSON.stringify(body) }).then(json),
  intel: (body) => fetch(base() + '/api/intel', { method: 'POST', headers: h(), body: JSON.stringify(body) }).then(json),
  taskDiff: (id) => fetch(base() + '/api/task/' + id + '/diff', { headers: h() }).then(json),
  taskCi: (id) => fetch(base() + `/api/task/${id}/ci`, { headers: h() }).then(json),
  terminal: (body) => fetch(base() + '/api/terminal', { method: 'POST', headers: h(), body: JSON.stringify(body) }).then(json),
  bench: () => fetch(base() + '/api/bench', { headers: h() }).then(json),
  settings: () => fetch(base() + '/api/settings', { headers: h() }).then(json),
  audit: () => fetch(base() + '/api/audit', { headers: h() }).then(json),
  addDevice: (name) => fetch(base() + '/api/devices', { method: 'POST', headers: h(), body: JSON.stringify({ name }) }).then(json),
  revokeDevice: (name) => fetch(base() + '/api/devices/revoke', { method: 'POST', headers: h(), body: JSON.stringify({ name }) }).then(json),
  models: () => fetch(base() + '/api/models', { headers: h() }).then(json),
  skill: (id) => fetch(base() + '/api/skills/' + encodeURIComponent(id), { headers: h() }).then(json),
  gateway: () => fetch(base() + '/api/gateway', { headers: h() }).then(json),
  assistantStatus: () => fetch(base() + '/api/assistant', { headers: h() }).then(json),
  assistant: (body) => fetch(base() + '/api/assistant', { method: 'POST', headers: h(), body: JSON.stringify(body) }).then(json),
  startWork: (body) => fetch(base() + '/api/work', { method: 'POST', headers: h(), body: JSON.stringify(body) }).then(json),
  startTask: (body) => fetch(base() + '/api/task', { method: 'POST', headers: h(), body: JSON.stringify(body) }).then(json),
  task: (id) => fetch(base() + '/api/task/' + id, { headers: h() }).then(json),
  tasks: () => fetch(base() + '/api/tasks', { headers: h() }).then(json),
  cancelTask: (id) => fetch(base() + '/api/task/' + id + '/cancel', { method: 'POST', headers: h(), body: '{}' }).then(json),
  // Live task output: NDJSON events {state}, {log}, {done}; fetch (not EventSource) so the token header can be sent.
  async streamTask(id, onEvent, signal) {
    const res = await fetch(base() + '/api/task/' + id + '/stream', { headers: h(), signal })
    if (!res.ok) throw new Error((await res.json().catch(() => ({}))).error || `HTTP ${res.status}`)
    const reader = res.body.getReader()
    const dec = new TextDecoder()
    let buf = ''
    for (;;) {
      const { done, value } = await reader.read()
      if (done) break
      buf += dec.decode(value, { stream: true })
      let i
      while ((i = buf.indexOf('\n')) >= 0) {
        const line = buf.slice(0, i).trim()
        buf = buf.slice(i + 1)
        if (line) onEvent(JSON.parse(line))
      }
    }
  },
  openPr: (id, body) => fetch(base() + '/api/task/' + id + '/pr', { method: 'POST', headers: h(), body: JSON.stringify(body || {}) }).then(json),
  keepTask: (id) => fetch(base() + '/api/task/' + id + '/keep', { method: 'POST', headers: h(), body: '{}' }).then(json),
  resumeTask: (id) => fetch(base() + '/api/task/' + id + '/resume', { method: 'POST', headers: h(), body: '{}' }).then(json),
  chat: (body, onEvent, signal) => ndjson('/api/chat', body, onEvent, signal),
  panel: (body, onEvent, signal) => ndjson('/api/panel', body, onEvent, signal),
}

async function ndjson(path, body, onEvent, signal) {
    const res = await fetch(base() + path, { method: 'POST', headers: h(), body: JSON.stringify(body), signal })
    if (!res.ok) throw new Error((await res.json().catch(() => ({}))).error || `HTTP ${res.status}`)
    const reader = res.body.getReader()
    const dec = new TextDecoder()
    let buf = ''
    for (;;) {
      const { done, value } = await reader.read()
      if (done) break
      buf += dec.decode(value, { stream: true })
      let i
      while ((i = buf.indexOf('\n')) >= 0) {
        const line = buf.slice(0, i).trim()
        buf = buf.slice(i + 1)
        if (line) onEvent(JSON.parse(line))
      }
    }
}
