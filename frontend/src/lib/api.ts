/** Languages a candidate can interview in (ids match the editor's language modes). */
export const LANGUAGES = { cpp: 'C++', java: 'Java', python: 'Python' } as const
export type Language = keyof typeof LANGUAGES

export type ProblemSummary = {
  id: string
  title: string
  difficulty: string
}

export type Problem = ProblemSummary & {
  statement: string
  examples: { input: string; output: string; explanation?: string | null }[]
  constraints: string[]
  starter_code: Record<Language, string>
}

export type TranscriptEntry = {
  kind: 'ai' | 'candidate'
  text: string
  elapsed_seconds: number
  phase: string
}

export type SessionData = {
  id: string
  problem: Problem
  language: Language
  language_name: string
  phase: string
  status: 'active' | 'debrief' | 'ended'
  hint_level_max: number
  elapsed_seconds: number
  interview_minutes: number
  transcript: TranscriptEntry[]
  code: string
  has_report: boolean
  feedback_enabled: boolean // off for the beta: no report or debrief
  beta_feedback_given: boolean
}

/** What a tester can tick under "Did anything go wrong?" ("none" stands alone). */
export type BetaProblem = 'interrupted' | 'slow' | 'misheard' | 'gave_away' | 'confusing' | 'audio' | 'none'

/** The beta form after the call. */
export type BetaFeedback = {
  understood: number // 1 to 5
  felt_real: number // 1 to 5
  problems: BetaProblem[]
  come_back: 'yes' | 'maybe' | 'no'
  comments: string
}

/** Sent by the server over the call whenever Ren updates the interview state. */
export type CallState = {
  phase: string
  hint_level_max: number
  status: 'active' | 'debrief' | 'ended'
}

/** One point in the feedback: a moment, and how it came across to the interviewer. */
export type FeedbackPoint = {
  time: string // for ordering only; never shown
  when: string // the moment in words
  what: string
  read: string
}

/** Ren's written feedback (she talks the same report through in the debrief). */
export type ReportData = {
  score: number | null // out of 10, worked out from hidden ratings; null when too short to score
  score_driver: string
  summary: string
  went_well: FeedbackPoint[]
  to_improve: (FeedbackPoint & { stronger: string })[]
  next_steps: { title: string; why: string; drill: string }[]
  intended_approach: string
  // Points Ren took back in the debrief, added when it ends.
  corrections?: { point: string; correction: string }[]
}

async function json<T>(res: Response): Promise<T> {
  if (!res.ok) {
    let detail = `${res.status} ${res.statusText}`
    try {
      const body = await res.json()
      if (body?.detail) detail = String(body.detail)
    } catch {
      /* not JSON */
    }
    throw new Error(detail)
  }
  return res.json() as Promise<T>
}

export const api = {
  problems: () => fetch('/api/problems').then((r) => json<ProblemSummary[]>(r)),

  createSession: (problemId: string, language: Language) =>
    fetch('/api/sessions', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ problem_id: problemId, language }),
    }).then((r) => json<SessionData>(r)),

  session: (id: string) => fetch(`/api/sessions/${id}`).then((r) => json<SessionData>(r)),

  betaFeedback: (id: string, form: BetaFeedback) =>
    fetch(`/api/sessions/${id}/beta-feedback`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(form),
    }).then((r) => {
      if (!r.ok) return json<never>(r)
    }),

  report: (id: string) =>
    fetch(`/api/sessions/${id}/report`, { method: 'POST' }).then((r) => json<ReportData>(r)),
}

/** Where the browser sends its WebRTC offer to join this interview's live call. */
export const callEndpoint = (sessionId: string) => `/api/sessions/${sessionId}/offer`

/** Before joining: is the call ready (voice downloaded, keys set)? null means yes. */
export async function callProblem(): Promise<string | null> {
  const res = await fetch('/api/health')
  const health = await json<{ call: string | null }>(res)
  return health.call
}

export function formatClock(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds))
  return `${String(Math.floor(s / 60)).padStart(2, '0')}:${String(s % 60).padStart(2, '0')}`
}
