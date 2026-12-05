import { useEffect, useMemo, useState } from 'react'
import { navigate } from '../App'
import { api, LANGUAGES, type Language, type ProblemSummary } from '../lib/api'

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

export default function Home() {
  const [problems, setProblems] = useState<ProblemSummary[] | null>(null)
  const [topic, setTopic] = useState<string | null>(null)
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

  const topics = useMemo(() => [...new Set((problems ?? []).map((p) => p.topic))].sort(), [problems])
  const visible = (problems ?? []).filter(
    (p) => (!topic || p.topic === topic) && (!difficulty || p.difficulty === difficulty),
  )

  async function start(problemId: string) {
    setStarting(problemId)
    try {
      const session = await api.createSession(problemId, language)
      navigate(`/interview/${session.id}`)
    } catch (e) {
      setError((e as Error).message)
      setStarting(null)
    }
  }

  return (
    <div className="home">
      <header className="home-header">
        <h1>Mock-AI</h1>
        <p>Practise a real coding interview out loud. Pick a topic and difficulty, then talk it through with your AI interviewer.</p>
      </header>

      {!CALLS_SUPPORTED && (
        <div className="notice">This browser can't make voice calls. Use a recent Chrome, Edge, Safari or Firefox.</div>
      )}
      {error && <div className="notice error">{error}</div>}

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
          <span className="filter-label">Topic</span>
          <button className={`chip ${!topic ? 'on' : ''}`} onClick={() => setTopic(null)}>All</button>
          {topics.map((t) => (
            <button key={t} className={`chip ${topic === t ? 'on' : ''}`} onClick={() => setTopic(t)}>
              {t.replace(/_/g, ' ')}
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
                <span className="muted">{p.topic.replace(/_/g, ' ')}</span>
                <span className="muted">{LANGUAGES[language]} · 45 min</span>
              </div>
            </div>
            <button className="primary" disabled={starting !== null} onClick={() => start(p.id)}>
              {starting === p.id ? 'Starting…' : 'Start interview'}
            </button>
          </div>
        ))}
      </section>
    </div>
  )
}
