// Dev-only mock of the new endpoints. Enabled with MOCK_API=1 `npm run dev`; never part of the build.
const cats = ['review', 'testing', 'debugging', 'refactor', 'docs', 'sql', 'security', 'design']
const skills = Array.from({ length: 640 }, (_, i) => ({
  id: `plug${i % 9}:skill-${i}`, name: `skill-${i}${i % 7 === 0 ? '-review' : ''}`,
  description: `Does thing number ${i}: a reasonably long one line description so we can see truncation behave on narrow screens.`,
  category: cats[i % cats.length], plugin: `plug${i % 9}`, coding_relevant: i % 3 !== 0,
}))
const agents = [
  { id: 'opencode', name: 'OpenCode', version: '1.2.3', wired: 'verified', style: 'Terminal agent; edits files and runs tests itself.' },
  { id: 'qwen', name: 'Qwen Code', version: '0.4', wired: 'configured', style: 'Gemini-CLI style, OpenAI-compatible backend.' },
  { id: 'pi', name: 'Pi', version: '0.9', wired: 'installed', style: 'Minimal harness.' },
  { id: 'codex', name: 'Codex CLI', version: null, wired: false, style: '' },
]
export default function mockApi() {
  return {
    name: 'mock-api',
    configureServer(server) {
      server.middlewares.use((req, res, next) => {
        const u = req.url.split('?')[0]
        const send = (o) => { res.setHeader('Content-Type', 'application/json'); res.end(JSON.stringify(o)) }
        if (u === '/api/agents') return send(agents)
        if (u === '/api/skills') return send(skills)
        if (u.startsWith('/api/skills/')) { const id = decodeURIComponent(u.slice(12)); const s = skills.find((x) => x.id === id); return s ? send({ ...s, prompt: `# ${s.name}\n\nYou are careful.\n`.repeat(40) }) : (res.statusCode = 404, send({ error: 'not found' })) }
        next()
      })
    },
  }
}
