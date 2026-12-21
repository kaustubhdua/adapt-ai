import { useEffect, useState } from 'react'
import { api } from './api.js'
import { useDebounced } from './common.jsx'

export const skillId = (s) => s.id ?? s.name

// Live routing preview. Debounced so typing does not hit the server on every key; a stale answer never replaces a newer one.
export function useAutoPlan(prompt, repo) {
  const p = useDebounced((prompt || '').trim(), 600)
  const r = useDebounced((repo || '').trim(), 600)
  const [st, setSt] = useState({ plan: null, err: '', loading: false })
  useEffect(() => {
    if (p.length < 4) { setSt({ plan: null, err: '', loading: false }); return }
    let live = true
    setSt((s) => ({ ...s, loading: true }))
    api.plan({ prompt: p, repo: r || undefined })
      .then((plan) => live && setSt({ plan, err: '', loading: false }))
      .catch((e) => live && setSt({ plan: null, err: e.message, loading: false }))
    return () => { live = false }
  }, [p, r])
  return st
}

const nm = (x) => (typeof x === 'string' ? x : x?.id ?? x?.name ?? '')

export function PlanLine({ st, prompt }) {
  const { plan, err, loading } = st
  if (!prompt || prompt.trim().length < 4) return <p className="plan note">Plan: type a task and the skill and agent are chosen for you.</p>
  if (err) return <p className="plan note" role="status">Plan unavailable ({err}). Auto choice still happens when you send.</p>
  if (!plan) return <p className="plan note" role="status">Plan: working it out.</p>
  const skills = (plan.skills || []).map(nm).filter(Boolean)
  const agents = (plan.agents || []).map(nm).filter(Boolean)
  return (
    <p className="plan" role="status" aria-live="polite" style={loading ? { opacity: 0.65 } : undefined}>
      <b>Plan</b> <span className="tag">{plan.task_type || 'other'}</span>
      {' '}skill: <code>{skills.length ? skills.join(', ') : 'none'}</code>
      {' '}agents: <code>{agents.length ? agents.slice(0, 3).join(' > ') : 'none'}</code>
      {plan.reason && <span className="note"> Why: {plan.reason.includes('; agent:') ? plan.reason.split('; agent:')[1].trim() : plan.reason}</span>}
    </p>
  )
}

// What the server actually used, from a chat or task response.
export function Chosen({ c }) {
  if (!c) return null
  const agent = c.agent || c.suggested_agent
  return (
    <p className="plan note" style={{ margin: '4px 0 0' }}>
      Used: {c.task_type && <span className="tag">{c.task_type}</span>} skill <code>{c.skill || 'none'}</code>{agent ? <> agent <code>{agent}</code></> : null}
      {c.reason ? ` — ${c.reason}` : ''}
    </p>
  )
}

// Auto by default; the manual pickers live in a closed <details>.
export function Overrides({ skills, skill, setSkill, agent, setAgent }) {
  const known = skills.some((s) => skillId(s) === skill)
  const manual = (skill && skill !== 'auto') || (agent && agent !== 'auto')
  return (
    <details className="override" open={manual ? true : undefined}>
      <summary>Override manually{manual ? ' (in use)' : ''}</summary>
      <div className="row" style={{ marginTop: 8 }}>
        <label className="field"><span>Skill</span>
          <select value={skill} onChange={(e) => setSkill(e.target.value)}>
            <option value="auto">Auto (recommended)</option>
            <option value="none">No skill</option>
            {skill && skill !== 'auto' && skill !== 'none' && !known && <option value={skill}>{skill}</option>}
            {skills.map((s) => <option key={skillId(s)} value={skillId(s)}>{s.name}</option>)}
          </select></label>
        {setAgent && (
          <label className="field"><span>Agent</span>
            <select value={agent} onChange={(e) => setAgent(e.target.value)}>
              <option value="auto">Auto (recommended): ranks agents and fails over</option>
              <option value="">Aider only, no failover</option>
            </select></label>
        )}
      </div>
    </details>
  )
}
