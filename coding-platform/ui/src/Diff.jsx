// Unified diff with added and removed lines coloured; file headers set apart. Plain text in, no HTML injected.
export default function Diff({ text }) {
  if (!text) return <p className="note">No changes.</p>
  const lines = text.split('\n')
  return (
    <pre className="diff" aria-label="Changes">
      {lines.map((l, i) => {
        const cls = l.startsWith('diff --git') ? 'file' : l.startsWith('@@') ? 'hunk' : l.startsWith('+') && !l.startsWith('+++') ? 'add'
          : l.startsWith('-') && !l.startsWith('---') ? 'del' : ''
        return <span key={i} className={cls}>{l}{'\n'}</span>
      })}
    </pre>
  )
}
