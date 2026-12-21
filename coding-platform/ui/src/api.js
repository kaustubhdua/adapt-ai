const token = () => document.querySelector('meta[name="ai-token"]')?.content || ''
const headers = { 'Content-Type': 'application/json' }
const h = () => ({ ...headers, 'X-AI-Token': token() })

async function json(res) {
  const data = await res.json().catch(() => ({}))
  if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`)
  return data
}

export const api = {
  status: () => fetch('/api/status', { headers: h() }).then(json),
  results: () => fetch('/api/results', { headers: h() }).then(json),
  search: (repo, q) => fetch('/api/search', { method: 'POST', headers: h(), body: JSON.stringify({ repo, q }) }).then(json),
  index: (repo) => fetch('/api/index', { method: 'POST', headers: h(), body: JSON.stringify({ repo }) }).then(json),
  skills: () => fetch('/api/skills', { headers: h() }).then(json),
  skillsList: ({ q, category }) => fetch('/api/skills?' + new URLSearchParams({ ...(q ? { q } : {}), ...(category ? { category } : {}) }), { headers: h() }).then(json),
  plan: (body) => fetch('/api/auto/plan', { method: 'POST', headers: h(), body: JSON.stringify(body) }).then(json),
  mcp: () => fetch('/api/mcp', { headers: h() }).then(json),
  agents: () => fetch('/api/agents', { headers: h() }).then(json),
  skill: (id) => fetch('/api/skills/' + encodeURIComponent(id), { headers: h() }).then(json),
  gateway: () => fetch('/api/gateway', { headers: h() }).then(json),
  assistantStatus: () => fetch('/api/assistant', { headers: h() }).then(json),
  assistant: (body) => fetch('/api/assistant', { method: 'POST', headers: h(), body: JSON.stringify(body) }).then(json),
  startWork: (body) => fetch('/api/work', { method: 'POST', headers: h(), body: JSON.stringify(body) }).then(json),
  startTask: (body) => fetch('/api/task', { method: 'POST', headers: h(), body: JSON.stringify(body) }).then(json),
  task: (id) => fetch('/api/task/' + id, { headers: h() }).then(json),
  async chat(body, onEvent, signal) {
    const res = await fetch('/api/chat', { method: 'POST', headers: h(), body: JSON.stringify(body), signal })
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
}
