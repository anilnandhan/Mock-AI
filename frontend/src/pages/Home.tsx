import { useEffect, useState } from 'react'
import { navigate } from '../App'
import AccountBar from '../components/AccountBar'
import { api, ApiError, LANGUAGES, type Language, type Me, type ProblemSummary } from '../lib/api'

const DIFFICULTIES = ['easy', 'medium', 'hard'] as const

const LANGUAGE_KEY = 'mock-ai:language'

function savedLanguage(): Language {
  try {
    const v = localStorage.getItem(LANGUAGE_KEY)
    if (v && v in LANGUAGES) return v as Language
  } catch {
    /* storage blocked */
  }
  return 'cpp'
}

const CALLS_SUPPORTED =
  typeof RTCPeerConnection !== 'undefined' && !!navigator.mediaDevices?.getUserMedia

/** "2 of 3 mocks left today", or why none can start. */
function allowance(me: Me): { text: string; blocked: boolean } | null {
  if (me.paused) return { text: 'Mocks are paused for the rest of this month. Please try again next month.', blocked: true }
  if (me.daily_limit === null) return null
  const left = Math.max(0, me.daily_limit - me.mocks_today)
  if (left === 0) return { text: `You've done today's ${me.daily_limit} mocks. You can do more tomorrow.`, blocked: true }
  return { text: `${left} of ${me.daily_limit} mock${me.daily_limit === 1 ? '' : 's'} left today`, blocked: false }
}

export default function Home({ me, onChanged }: { me: Me; onChanged: () => unknown }) {
  const [problems, setProblems] = useState<ProblemSummary[] | null>(null)
  const [difficulty, setDifficulty] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [starting, setStarting] = useState<string | null>(null)
  const [language, setLanguage] = useState<Language>(savedLanguage)

  function pickLanguage(l: Language) {
    setLanguage(l)
    try {
      localStorage.setItem(LANGUAGE_KEY, l)
    } catch {
      /* storage blocked */
    }
  }

  useEffect(() => {
    api.problems().then(setProblems).catch((e) => setError(`Could not reach the backend: ${e.message}`))
  }, [])

  // Back from an interview: the count of today's mocks may have changed.
  useEffect(() => {
    onChanged()
  }, [onChanged])

  const limit = allowance(me)

  // Topics are never shown: knowing it's a "stack" problem gives away the approach.
  const visible = (problems ?? []).filter((p) => !difficulty || p.difficulty === difficulty)

  async function start(problemId: string) {
    setStarting(problemId)
    try {
      const session = await api.createSession(problemId, language)
      navigate(`/interview/${session.id}`)
    } catch (e) {
      if (e instanceof ApiError && e.status === 409 && e.sessionId) {
        navigate(`/interview/${e.sessionId}`) // one at a time: back to the one in progress
        return
      }
      setError((e as Error).message)
      setStarting(null)
      if (e instanceof ApiError && (e.status === 429 || e.status === 503)) onChanged()
    }
  }

  return (
    <div className="home">
      <AccountBar me={me} />
      <header className="home-header">
        <h1>Mock-AI</h1>
        <p>Practise a real coding interview out loud. Pick a problem, then talk it through with your AI interviewer.</p>
      </header>

      {!CALLS_SUPPORTED && (
        <div className="notice">This browser can't make voice calls. Use a recent Chrome, Edge, Safari or Firefox.</div>
      )}
      {me.unfinished_session_id && (
        <div className="notice">
          You have an interview in progress.{' '}
          <button className="link" onClick={() => navigate(`/interview/${me.unfinished_session_id}`)}>
            Go back to it
          </button>
        </div>
      )}
      {limit?.blocked && <div className="notice">{limit.text}</div>}
      {error && error !== limit?.text && <div className="notice error">{error}</div>}
      {limit && !limit.blocked && <p className="muted mocks-left">{limit.text}</p>}

      <section className="filters">
        <div className="filter-row">
          <span className="filter-label">Language</span>
          {(Object.keys(LANGUAGES) as Language[]).map((l) => (
            <button key={l} className={`chip ${language === l ? 'on' : ''}`} onClick={() => pickLanguage(l)}>
              {LANGUAGES[l]}
            </button>
          ))}
        </div>
        <div className="filter-row">
          <span className="filter-label">Difficulty</span>
          <button className={`chip ${!difficulty ? 'on' : ''}`} onClick={() => setDifficulty(null)}>All</button>
          {DIFFICULTIES.map((d) => (
            <button key={d} className={`chip ${difficulty === d ? 'on' : ''}`} onClick={() => setDifficulty(d)}>
              {d}
            </button>
          ))}
        </div>
      </section>

      <section className="problem-list">
        {problems === null && !error && <p className="muted">Loading problems…</p>}
        {problems !== null && visible.length === 0 && <p className="muted">No problems match these filters yet.</p>}
        {visible.map((p) => (
          <div key={p.id} className="problem-card">
            <div>
              <div className="problem-title">{p.title}</div>
              <div className="problem-meta">
                <span className={`badge ${p.difficulty}`}>{p.difficulty}</span>
                <span className="muted">{LANGUAGES[language]} · 45 min</span>
              </div>
            </div>
            <button className="primary" disabled={starting !== null || !!limit?.blocked} onClick={() => start(p.id)}>
              {starting === p.id ? 'Starting…' : 'Start interview'}
            </button>
          </div>
        ))}
      </section>
    </div>
  )
}
