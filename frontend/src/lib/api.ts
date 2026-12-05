/** Languages a candidate can interview in (ids match the editor's language modes). */
export const LANGUAGES = { cpp: 'C++', java: 'Java', python: 'Python' } as const
export type Language = keyof typeof LANGUAGES

export type ProblemSummary = {
  id: string
  title: string
  topic: string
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
  | 'problem_understanding'
  | 'approach'
  | 'complexity'
  | 'code_quality'
  | 'testing'
  | 'communication'

export type Verdict = 'below_bar' | 'close' | 'at_bar'

/** One thing the candidate did well, or one to improve, tied to a moment. */
export type ReportPoint = { time: string; title: string; detail: string }

export type ReportData = {
  verdict: Verdict
  verdict_line: string
  did_well: ReportPoint[]
  improve: ReportPoint[]
  scores: { area: ScoreArea; score: 1 | 2 | 3 | 4; reason: string }[]
  suggestions: { kind: 'habit' | 'practice'; lead: string; text: string }[]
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
