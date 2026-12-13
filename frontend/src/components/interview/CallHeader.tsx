import { navigate } from '../../App'
import { formatClock } from '../../lib/api'

const PHASE_LABELS: Record<string, string> = {
  intro: 'Intro',
  clarify: 'Clarify',
  approach: 'Approach',
  code: 'Code',
  dry_run: 'Dry run',
  follow_up: 'Follow-up',
  wrap_up: 'Wrap-up',
}

/** The top bar: problem title, the interview phases, and the time left. */
export default function CallHeader({ title, phase, debrief, remaining }: {
  title: string
  phase: string
  debrief: boolean
  remaining: number
}) {
  return (
    <header className="call-top">
      <button className="link" onClick={() => navigate('/')}>← Mock-AI</button>
      <div className="title">{title}</div>
      <div className="phases">
        {Object.entries(PHASE_LABELS).map(([key, label]) => (
          <span key={key} className={`phase ${key === phase && !debrief ? 'current' : ''}`}>{label}</span>
        ))}
        {debrief && <span className="phase current">Debrief</span>}
      </div>
      <div className={`clock ${remaining < 300 && !debrief ? 'warn' : ''}`}>{debrief ? 'Debrief' : formatClock(remaining)}</div>
    </header>
  )
}
