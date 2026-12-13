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
}

/** Sent by the server over the call whenever Ren updates the interview state. */
export type CallState = {
  phase: string
  hint_level_max: number
  status: 'active' | 'debrief' | 'ended'
}

export type ScoreArea =
  | 'problem_solving'
  | 'coding'
  | 'testing'
  | 'follow_up'
  | 'communication'
  | 'clarifying'

export type Verdict = 'no_hire' | 'lean_no_hire' | 'lean_hire' | 'hire' | 'not_enough'

/** A moment that mattered, and how it came across to the interviewer. */
export type Moment = {
  time: string // for ordering only; never shown
  when?: string // the moment in words (older reports have none)
  kind: 'strength' | 'concern'
  what: string
  read: string
  stronger: string
}

/** The mentor's assessment: the written report (Ren uses the same one in the debrief). */
export type ReportData = {
  verdict: Verdict
  verdict_line: string
  summary: string
  moments: Moment[]
  scores: { area: ScoreArea; score: number; reason: string }[] // 1-5; 0 = not reached
  practise: { title: string; why: string; drill: string }[]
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
