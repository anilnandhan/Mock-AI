import { useState } from 'react'
import { navigate } from '../App'
import { api, type BetaFeedback, type BetaProblem } from '../lib/api'

type Rating = 'understood' | 'felt_real'
type ComeBack = BetaFeedback['come_back']

const RATINGS: { key: Rating; label: string; hint: string }[] = [
  { key: 'understood', label: 'Did Ren understand you?', hint: 'Heard your words and followed your thinking' },
  { key: 'felt_real', label: 'Did it feel like a real interview?', hint: 'The questions, hints, follow-ups and pace' },
]

const PROBLEMS: { key: BetaProblem; label: string }[] = [
  { key: 'interrupted', label: 'Ren interrupted me or talked over me' },
  { key: 'slow', label: 'Long pauses before Ren replied' },
  { key: 'misheard', label: 'Ren misheard what I said' },
  { key: 'gave_away', label: 'Ren gave away too much of the answer' },
  { key: 'confusing', label: "Ren's questions or hints were confusing" },
  { key: 'audio', label: 'Audio or connection problems' },
  { key: 'none', label: 'Nothing went wrong' },
]

const COME_BACK: { key: ComeBack; label: string }[] = [
  { key: 'yes', label: 'Yes' },
  { key: 'maybe', label: 'Maybe' },
  { key: 'no', label: 'No' },
]

/**
 * The beta form after the call: how the interview with Ren went, specific enough to act on.
 * Feedback on the candidate's own interview is off for the beta; this is their feedback on us.
 */
export default function BetaFeedbackForm({ sessionId, alreadyGiven }: { sessionId: string; alreadyGiven: boolean }) {
  const [ratings, setRatings] = useState<Partial<Record<Rating, number>>>({})
  const [problems, setProblems] = useState<BetaProblem[]>([])
  const [comeBack, setComeBack] = useState<ComeBack | null>(null)
  const [comments, setComments] = useState('')
  const [state, setState] = useState<'open' | 'sending' | 'sent'>(alreadyGiven ? 'sent' : 'open')
  const [error, setError] = useState<string | null>(null)

  if (state === 'sent') {
    return (
      <div className="beta-form">
        <h2>Thank you</h2>
        <p className="muted">Your feedback helps us make Ren better.</p>
        <div className="row">
          <button className="primary big" onClick={() => navigate('/')}>New interview</button>
        </div>
      </div>
    )
  }

  // "Nothing went wrong" and the problems rule each other out.
  function toggleProblem(key: BetaProblem) {
    setProblems((ps) => {
      if (ps.includes(key)) return ps.filter((p) => p !== key)
      return key === 'none' ? ['none'] : [...ps.filter((p) => p !== 'none'), key]
    })
  }

  const complete = RATINGS.every((q) => ratings[q.key]) && problems.length > 0 && comeBack !== null

  async function submit() {
    if (!complete || !comeBack) return
    setState('sending')
    setError(null)
    try {
      await api.betaFeedback(sessionId, {
        understood: ratings.understood!,
        felt_real: ratings.felt_real!,
        problems,
        come_back: comeBack,
        comments,
      })
      setState('sent')
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Could not send your feedback')
      setState('open')
    }
  }

  return (
    <form className="beta-form" onSubmit={(e) => { e.preventDefault(); void submit() }}>
      <h2>How did it feel?</h2>
      <p className="muted">Thanks for trying the beta. It takes under a minute.</p>

      {RATINGS.map((q) => (
        <fieldset key={q.key} className="rating">
          <legend>
            {q.label}
            <span className="muted">{q.hint}</span>
          </legend>
          <div className="rating-scale" role="radiogroup" aria-label={q.label}>
            {[1, 2, 3, 4, 5].map((n) => (
              <button key={n} type="button" role="radio" aria-checked={ratings[q.key] === n}
                className={ratings[q.key] === n ? 'on' : ''}
                onClick={() => setRatings((r) => ({ ...r, [q.key]: n }))}>
                {n}
              </button>
            ))}
          </div>
          <div className="rating-ends muted"><span>Not at all</span><span>Completely</span></div>
        </fieldset>
      ))}

      <fieldset className="rating">
        <legend>
          Did anything go wrong?
          <span className="muted">Tick all that apply</span>
        </legend>
        <div className="problem-list">
          {PROBLEMS.map((p) => (
            <label key={p.key} className={problems.includes(p.key) ? 'on' : ''}>
              <input type="checkbox" checked={problems.includes(p.key)} onChange={() => toggleProblem(p.key)} />
              {p.label}
            </label>
          ))}
        </div>
      </fieldset>

      <fieldset className="rating">
        <legend>Would you practise with Ren again?</legend>
        <div className="rating-scale three" role="radiogroup" aria-label="Would you practise with Ren again?">
          {COME_BACK.map((c) => (
            <button key={c.key} type="button" role="radio" aria-checked={comeBack === c.key}
              className={comeBack === c.key ? 'on' : ''} onClick={() => setComeBack(c.key)}>
              {c.label}
            </button>
          ))}
        </div>
      </fieldset>

      <label className="comments">
        <span>Anything else? <span className="muted">(optional)</span></span>
        <textarea rows={3} maxLength={4000} value={comments} onChange={(e) => setComments(e.target.value)}
          placeholder="What felt off, or what you liked" />
      </label>
      {error && <p className="notice error">{error}</p>}
      <div className="row">
        <button type="submit" className="primary big" disabled={!complete || state === 'sending'}>
          {state === 'sending' ? 'Sending…' : 'Send feedback'}
        </button>
        <button type="button" className="big ghost" onClick={() => navigate('/')}>Skip</button>
      </div>
    </form>
  )
}
