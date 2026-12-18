import { authHeaders } from './auth'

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

/** The signed-in user, from the backend (which decides who is invited). */
export type Me = {
  email: string
  name: string
  access: 'admin' | 'invited' | 'waiting'
  daily_limit: number | null // null: no limit (admins)
  mocks_today: number
  unfinished_session_id: string | null // an interview to go back to
  paused: boolean // the monthly spend cap is reached
}

export type InviteRow = { email: string; name: string; added_by: string; at: string; signed_in: boolean; mocks: number }
export type AccessRequestRow = { email: string; name: string; first_at: string; last_at: string }
export type Invites = { invited: InviteRow[]; requests: AccessRequestRow[]; admins: string[]; signup_mode: string }

/** A failed request: the HTTP status, the server's message, and (for 409) the interview in progress. */
export class ApiError extends Error {
  status: number
  sessionId: string | null

  constructor(status: number, message: string, sessionId: string | null = null) {
    super(message)
    this.status = status
    this.sessionId = sessionId
  }
}

async function json<T>(res: Response): Promise<T> {
  if (!res.ok) {
    let message = `${res.status} ${res.statusText}`
    let sessionId: string | null = null
    try {
      const body = await res.json()
      const detail = body?.detail
      if (typeof detail === 'string') message = detail
      else if (detail?.message) {
        message = String(detail.message)
        sessionId = detail.session_id ?? null
      }
    } catch {
      /* not JSON */
    }
    throw new ApiError(res.status, message, sessionId)
  }
  if (res.status === 204) return undefined as T
  return res.json() as Promise<T>
}

/** fetch() with the sign-in token added. */
async function call(path: string, init: RequestInit = {}): Promise<Response> {
  const headers = { ...(init.body ? { 'Content-Type': 'application/json' } : {}), ...(await authHeaders()), ...init.headers }
  return fetch(path, { ...init, headers })
}

const post = (path: string, body?: unknown) =>
  call(path, { method: 'POST', ...(body === undefined ? {} : { body: JSON.stringify(body) }) })

export const api = {
  problems: () => fetch('/api/problems').then((r) => json<ProblemSummary[]>(r)),

  me: () => call('/api/me').then((r) => json<Me>(r)),

  createSession: (problemId: string, language: Language) =>
    post('/api/sessions', { problem_id: problemId, language }).then((r) => json<SessionData>(r)),

  session: (id: string) => call(`/api/sessions/${id}`).then((r) => json<SessionData>(r)),

  betaFeedback: (id: string, form: BetaFeedback) =>
    post(`/api/sessions/${id}/beta-feedback`, form).then((r) => json<void>(r)),

  report: (id: string) => post(`/api/sessions/${id}/report`).then((r) => json<ReportData>(r)),

  invites: () => call('/api/admin/invites').then((r) => json<Invites>(r)),
  invite: (email: string) => post('/api/admin/invites', { email }).then((r) => json<void>(r)),
  uninvite: (email: string) =>
    call(`/api/admin/invites/${encodeURIComponent(email)}`, { method: 'DELETE' }).then((r) => json<void>(r)),
  dismissRequest: (email: string) =>
    call(`/api/admin/requests/${encodeURIComponent(email)}`, { method: 'DELETE' }).then((r) => json<void>(r)),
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
