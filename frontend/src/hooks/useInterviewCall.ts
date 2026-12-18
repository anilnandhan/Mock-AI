import { PipecatClient, type BotOutputData, type TranscriptData } from '@pipecat-ai/client-js'
import { SmallWebRTCTransport } from '@pipecat-ai/small-webrtc-transport'
import { useCallback, useEffect, useRef, useState } from 'react'
import { navigate } from '../App'
import { authHeaders } from '../lib/auth'
import { api, callEndpoint, callProblem, type CallState, type SessionData } from '../lib/api'
import { dlog, setDebugSession } from '../lib/debug'
import { spokenSoFar, upsertLast, type ChatMessage } from '../lib/transcript'

/**
 * The live interview call (Pipecat over WebRTC). The server decides when the candidate
 * has finished speaking and when Ren talks; this hook joins the call, plays Ren's voice,
 * builds the transcript, and sends code edits, typed messages and "end" over the call.
 *
 *   ready ──Join──► connecting ──► live ──Ren says goodbye──► ended
 *                                   └──connection lost──► dropped ──Rejoin──► connecting
 *
 * After the interview's goodbye the call stays live for the mentor debrief (`debrief`):
 * Ren talks with the candidate about how it went, then hangs up.
 */
export type Mode = 'loading' | 'ready' | 'connecting' | 'live' | 'dropped' | 'ended'

const CODE_SEND_DELAY_MS = 600

export function useInterviewCall(sessionId: string) {
  const [session, setSession] = useState<SessionData | null>(null)
  const [mode, setMode] = useState<Mode>('loading')
  const [messages, setMessages] = useState<ChatMessage[]>([])
  const [phase, setPhase] = useState('intro')
  const [error, setError] = useState<string | null>(null)
  const [micOn, setMicOn] = useState(true)
  const [micError, setMicError] = useState<string | null>(null)
  const [renTalking, setRenTalking] = useState(false)
  const [youTalking, setYouTalking] = useState(false)
  const [interim, setInterim] = useState('')
  const [ending, setEnding] = useState(false)
  // The interview is over and Ren is mentoring the candidate (the call is still live).
  const [debrief, setDebrief] = useState(false)
  // After the goodbye: talk it through with Ren, or read the report.
  const [choosing, setChoosing] = useState(false)
  const [now, setNow] = useState(Date.now())

  const toReport = useRef(false)
  const choiceOffered = useRef(false)
  const debriefRef = useRef(false)
  const client = useRef<PipecatClient | null>(null)
  const renAudio = useRef<HTMLAudioElement>(null)
  const code = useRef('')
  const codeTimer = useRef<number | null>(null)
  const startedAt = useRef(Date.now())
  // A new interview's clock starts when Ren is ready, not during the pre-call check.
  const notStarted = useRef(false)
  const endedRef = useRef(false)
  // The reply Ren is giving now (sentence id -> spoken part) and whose turn is open.
  const renSegments = useRef(new Map<number, string>())
  const renTurnOpen = useRef(false)
  const youTurnOpen = useRef(false)

  // Load the session.
  useEffect(() => {
    setDebugSession(sessionId)
    dlog('interview page opened', { browser: navigator.userAgent })
    api
      .session(sessionId)
      .then((s) => {
        setSession(s)
        setPhase(s.phase)
        code.current = s.code
        startedAt.current = Date.now() - s.elapsed_seconds * 1000
        notStarted.current = s.transcript.length === 0 && s.status === 'active'
        setMessages(s.transcript.map((t) => ({ role: t.kind, text: t.text })))
        endedRef.current = s.status === 'ended'
        debriefRef.current = s.status === 'debrief'
        setDebrief(s.status === 'debrief')
        setMode(s.status === 'ended' ? 'ended' : 'ready')
      })
      .catch((e) => {
        dlog('session load failed', { message: e.message }, 'error')
        setError(e.message)
      })
    return () => {
      void client.current?.disconnect()
      client.current = null
      setDebugSession(null)
    }
  }, [sessionId])

  // Clock.
  useEffect(() => {
    const id = window.setInterval(() => setNow(Date.now()), 1000)
    return () => window.clearInterval(id)
  }, [])

  // ---- what happens on the call ---------------------------------------------------

  const onRenOutput = useCallback((d: BotOutputData) => {
    if (d.will_be_spoken === false || d.segment_id === undefined) return
    const status = d.spoken_status
    const text =
      status === 'completed' || status === undefined
        ? d.text
        : status === 'in-progress'
          ? (d.spoken_progress?.accumulated_text ?? '')
          : ''
    if (!renTurnOpen.current) {
      renSegments.current = new Map()
      youTurnOpen.current = false
    }
    renSegments.current.set(d.segment_id, text.trim())
    const shown = spokenSoFar(renSegments.current)
    if (!shown) return
    const open = renTurnOpen.current
    renTurnOpen.current = true
    setMessages((m) => upsertLast(m, 'ai', shown, open))
  }, [])

  const onYourWords = useCallback((d: TranscriptData) => {
    if (!d.final) {
      setInterim(d.text)
      return
    }
    setInterim('')
    const text = d.text.trim()
    if (!text) return
    renTurnOpen.current = false
    const open = youTurnOpen.current
    youTurnOpen.current = true
    setMessages((m) => {
      const last = m[m.length - 1]
      const joined = open && last?.role === 'candidate' ? `${last.text} ${text}` : text
      return upsertLast(m, 'candidate', joined, open)
    })
  }, [])

  const onServerMessage = useCallback((data: unknown) => {
    const msg = data as { type?: string } & Partial<CallState>
    if (msg.type === 'state') {
      if (msg.phase) setPhase(msg.phase)
      if (msg.status === 'debrief' && !debriefRef.current) {
        dlog('call: debrief starts')
        debriefRef.current = true
        renTurnOpen.current = false // Ren's debrief opening gets its own bubble, not glued to the goodbye
        setDebrief(true)
        setEnding(false)
      }
      dlog('call: state', { phase: msg.phase, status: msg.status })
    } else if (msg.type === 'choose_feedback') {
      dlog('call: choose debrief or report')
      choiceOffered.current = true
      setEnding(false)
      setChoosing(true)
    } else if (msg.type === 'ended') {
      dlog('call: interview over')
      endedRef.current = true
      setEnding(false)
      setChoosing(false)
      setMode('ended')
      void client.current?.disconnect()
      if (toReport.current) navigate(`/report/${sessionId}`)
    }
  }, [sessionId])

  const sendCode = useCallback(() => {
    if (codeTimer.current !== null) window.clearTimeout(codeTimer.current)
    codeTimer.current = null
    if (client.current?.connected) client.current.sendClientMessage('code', { code: code.current })
  }, [])

  // ---- what the candidate does ------------------------------------------------------

  async function join() {
    if (mode === 'connecting') return
    setError(null)
    setMicError(null)
    const problem = await callProblem().catch((e: Error) => e.message)
    if (problem) {
      setError(problem)
      return
    }
    setMode('connecting')
    dlog('call: joining')
    const pc = new PipecatClient({
      transport: new SmallWebRTCTransport(),
      enableMic: true,
      enableCam: false,
      callbacks: {
        onConnected: () => dlog('call: connected'),
        onBotReady: () => {
          dlog('call: Ren is ready')
          if (notStarted.current) {
            notStarted.current = false
            startedAt.current = Date.now()
          }
          setMode('live')
          sendCode()
        },
        onDisconnected: () => {
          dlog('call: disconnected', { ended: endedRef.current })
          setRenTalking(false)
          setYouTalking(false)
          setInterim('')
          setMode(endedRef.current ? 'ended' : 'dropped')
        },
        onTrackStarted: (track, participant) => {
          if (participant?.local || track.kind !== 'audio' || !renAudio.current) return
          renAudio.current.srcObject = new MediaStream([track])
          renAudio.current.play().catch((e) => dlog('call: could not play Ren', { message: String(e) }, 'warn'))
        },
        onBotStartedSpeaking: () => {
          setRenTalking(true)
          youTurnOpen.current = false
        },
        onBotStoppedSpeaking: () => setRenTalking(false),
        onUserStartedSpeaking: () => setYouTalking(true),
        onUserStoppedSpeaking: () => setYouTalking(false),
        onUserTranscript: onYourWords,
        onBotOutput: onRenOutput,
        onServerMessage,
        onDeviceError: (e) => {
          dlog('call: mic problem', { error: JSON.stringify(e).slice(0, 300) }, 'warn')
          setMicError('Microphone unavailable. Allow it in the address bar, then rejoin.')
        },
        onError: (e) => dlog('call: error', { error: JSON.stringify(e?.data ?? e).slice(0, 300) }, 'error'),
      },
    })
    client.current = pc
    try {
      // The sign-in token goes with the offer and every ICE update (the backend checks both).
      const headers = new Headers(await authHeaders())
      await pc.connect({ webrtcRequestParams: { endpoint: callEndpoint(sessionId), headers } })
      setMicOn(pc.isMicEnabled)
    } catch (e) {
      dlog('call: could not join', { message: String(e) }, 'error')
      client.current = null
      setError('Could not join the call. Check that the backend is running, then try again.')
      setMode(endedRef.current ? 'ended' : messages.length ? 'dropped' : 'ready')
    }
  }

  function toggleMic() {
    const next = !micOn
    client.current?.enableMic(next)
    setMicOn(next)
    dlog(`mic ${next ? 'on' : 'off'}`)
  }

  /** The candidate edited their code: send it once they pause typing. */
  function codeChanged(value: string) {
    code.current = value
    if (codeTimer.current !== null) window.clearTimeout(codeTimer.current)
    codeTimer.current = window.setTimeout(sendCode, CODE_SEND_DELAY_MS)
  }

  /** Send a typed message to Ren; false if it could not be sent. */
  function sendTyped(raw: string): boolean {
    const text = raw.trim()
    if (!text || !client.current?.connected) return false
    sendCode()
    client.current.sendClientMessage('typed', { text })
    renTurnOpen.current = false
    youTurnOpen.current = false
    setMessages((m) => [...m, { role: 'candidate', text }])
    dlog('typed message sent', { chars: text.length })
    return true
  }

  function chooseFeedback(choice: 'debrief' | 'report') {
    dlog('feedback choice', { choice })
    setChoosing(false)
    toReport.current = choice === 'report'
    client.current?.sendClientMessage('feedback', { choice })
  }

  /** End the interview (or finish the debrief); leave the page if not on a call. */
  function end() {
    if (mode !== 'live') {
      navigate('/')
      return
    }
    setEnding(true)
    sendCode()
    client.current?.sendClientMessage('end')
    const inDebrief = debriefRef.current
    dlog(inDebrief ? 'candidate finished the debrief' : 'candidate ended the interview')
    // If Ren's goodbye never arrives, hang up anyway (after the interview's goodbye,
    // the feedback choice or the debrief starting counts as arriving).
    window.setTimeout(() => {
      if (endedRef.current || (!inDebrief && (debriefRef.current || choiceOffered.current))) return
      dlog('no goodbye from Ren; hanging up', undefined, 'warn')
      endedRef.current = true
      setMode('ended')
      void client.current?.disconnect()
    }, 30_000)
  }

  const elapsed = !session || notStarted.current ? 0 : Math.min((now - startedAt.current) / 1000, session.interview_minutes * 60)

  return {
    session, mode, messages, phase, error, micOn, micError, renTalking, youTalking, interim, ending, debrief, choosing,
    elapsed, renAudio,
    join, toggleMic, codeChanged, sendTyped, chooseFeedback, end,
  }
}

export type InterviewCall = ReturnType<typeof useInterviewCall>
