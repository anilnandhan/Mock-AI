import { useEffect, useState } from 'react'
import { navigate } from '../App'
import { api, type ReportData, type ReportPoint, type SessionData, type Verdict } from '../lib/api'
import { REPORTS_ENABLED } from '../lib/features'

const VERDICTS: Record<Verdict, { label: string; cls: string }> = {
  below_bar: { label: 'Below the bar', cls: 'bad' },
  close: { label: 'Close to the bar', cls: 'warn' },
  at_bar: { label: 'At the bar', cls: 'good' },
}

// Approach and communication first: they are what interviewers judge most.
const AREAS: Record<string, string> = {
  approach: 'Approach',
  communication: 'Communication',
  problem_understanding: 'Understanding',
  complexity: 'Complexity',
  testing: 'Testing',
  code_quality: 'Code',
}
const AREA_ORDER = Object.keys(AREAS)

function Points({ items }: { items: ReportPoint[] }) {
  return (
    <ul className="points">
      {items.map((p, i) => (
        <li key={i}>
          <span className="point-time">{p.time}</span>
          <div>
            <b>{p.title}.</b> <span className="muted">{p.detail}</span>
          </div>
        </li>
      ))}
    </ul>
  )
}

/**
 * The written feedback: what you did well, what to improve, scores and why, and
 * suggestions for before the next mock. Short enough to read in about a minute.
 */
export default function Report({ sessionId }: { sessionId: string }) {
  const [session, setSession] = useState<SessionData | null>(null)
  const [report, setReport] = useState<ReportData | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    api.session(sessionId).then(setSession).catch(() => {})
  }, [sessionId])

  useEffect(() => {
    if (!REPORTS_ENABLED) return
    setError(null)
    api.report(sessionId).then(setReport).catch((e) => setError(e.message))
  }, [sessionId, attempt])

  if (!REPORTS_ENABLED) {
    return (
      <div className="center-page">
        <p>Reports are turned off while we test the conversation.</p>
        <p className="muted">Set VITE_ENABLE_REPORTS=true in frontend/.env.local and restart the frontend to turn them back on.</p>
        <button onClick={() => navigate('/')}>Home</button>
      </div>
    )
  }

  if (error) {
    return (
      <div className="center-page">
        <p className="notice error">{error}</p>
        <div className="row">
          <button onClick={() => setAttempt((a) => a + 1)}>Try again</button>
          <button onClick={() => navigate('/')}>Home</button>
        </div>
      </div>
    )
  }

  if (!report) {
    return (
      <div className="center-page">
        <div className="spinner" />
        <p>Ren is reviewing your interview…</p>
        <p className="muted">This usually takes under a minute.</p>
      </div>
    )
  }

  const v = VERDICTS[report.verdict] ?? VERDICTS.close
  const scores = [...report.scores].sort((a, b) => AREA_ORDER.indexOf(a.area) - AREA_ORDER.indexOf(b.area))

  return (
    <div className="report">
      <button className="link" onClick={() => navigate('/')}>← Home</button>
      <header className="report-head">
        <div className="muted">Your feedback{session ? ` · ${session.problem.title}` : ''}</div>
        <p className="verdict-line">
          <span className={`pill ${v.cls}`}>{v.label}</span> {report.verdict_line}
        </p>
      </header>

      <section className="card">
        <h2>What you did well</h2>
        <Points items={report.did_well} />
      </section>

      <section className="card">
        <h2>What you can improve</h2>
        <Points items={report.improve} />
      </section>

      <section className="card">
        <h2>Scores and why</h2>
        <p className="muted small">Against a product-company bar. Approach and communication count most.</p>
        <div className="score-rows">
          {scores.map((s) => (
            <div key={s.area} className="score-row">
              <span className="score-area">{AREAS[s.area] ?? s.area}</span>
              <span className="score-bar" aria-label={`${s.score} out of 4`}>
                {[1, 2, 3, 4].map((n) => <i key={n} className={n <= s.score ? `on s${s.score}` : ''} />)}
              </span>
              <span className="muted">{s.reason}</span>
            </div>
          ))}
        </div>
      </section>

      <section className="card">
        <h2>Suggestions</h2>
        <ul className="suggestions">
          {report.suggestions.map((s, i) => (
            <li key={i}>
              <b>{s.lead}:</b> {s.text}
            </li>
          ))}
        </ul>
      </section>
    </div>
  )
}
