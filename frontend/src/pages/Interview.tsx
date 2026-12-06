import Editor, { type OnMount } from '@monaco-editor/react'
import { PipecatClient, type BotOutputData, type TranscriptData } from '@pipecat-ai/client-js'
import { SmallWebRTCTransport } from '@pipecat-ai/small-webrtc-transport'
import { useCallback, useEffect, useRef, useState } from 'react'
import { navigate } from '../App'
import PreCallCheck from '../components/PreCallCheck'
import { api, callEndpoint, callProblem, formatClock, type CallState, type SessionData } from '../lib/api'
import { dlog, setDebugSession } from '../lib/debug'
import { REPORTS_ENABLED, TYPING_ENABLED } from '../lib/features'
import {
  CaptionsIcon, ChatIcon, DocIcon, HangUpIcon, MicIcon, MicOffIcon,
} from '../components/Icons'

/**
 * The interview is a live voice call (Pipecat over WebRTC). The server decides when
 * the candidate has finished speaking and when Ren talks; this page shows the call,
 * plays Ren's voice, and sends code edits, typed messages and "end" over the call.
 *
 *   ready ──Join──► connecting ──► live ──Ren says goodbye──► ended
 *                                   └──connection lost──► dropped ──Rejoin──► connecting
 *
 * After the interview's goodbye the call stays live for the mentor debrief (`debrief`):
 * Ren talks with the candidate about how it went, then hangs up.
 */
type Mode = 'loading' | 'ready' | 'connecting' | 'live' | 'dropped' | 'ended'

type ChatMessage = { role: 'ai' | 'candidate'; text: string }

const CODE_SEND_DELAY_MS = 600

/** On/off preferences remembered in this browser. */
function loadFlag(key: string, fallback: boolean) {
  try {
    const v = localStorage.getItem(key)
    return v === null ? fallback : v !== 'off'
  } catch {
    return fallback
  }
}

function saveFlag(key: string, on: boolean) {
  try {
    localStorage.setItem(key, on ? 'on' : 'off')
  } catch {
    /* private mode: the setting just isn't remembered */
  }
}

const PHASE_LABELS: Record<string, string> = {
  intro: 'Intro',
  clarify: 'Clarify',
  approach: 'Approach',
  code: 'Code',
  dry_run: 'Dry run',
  follow_up: 'Follow-up',
  wrap_up: 'Wrap-up',
}

/** What Ren has said so far in one reply: each sentence as far as it has been spoken. */
function spokenSoFar(segments: Map<number, string>): string {
  return [...segments.entries()]
    .sort(([a], [b]) => a - b)
    .map(([, text]) => text)
    .filter(Boolean)
    .join(' ')
}

/** The last n words, with an ellipsis when cut. */
function lastWords(text: string, n: number): string {
  const words = text.trim().split(/\s+/)
  return (words.length > n ? '… ' : '') + words.slice(-n).join(' ')
}

/** Replace the last message if it has this role, otherwise add one. */
function upsertLast(m: ChatMessage[], role: ChatMessage['role'], text: string, open: boolean): ChatMessage[] {
  const last = m[m.length - 1]
  if (open && last?.role === role) return last.text === text ? m : [...m.slice(0, -1), { role, text }]
  return [...m, { role, text }]
}

export default function Interview({ sessionId }: { sessionId: string }) {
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
  const [typed, setTyped] = useState('')
  const [ending, setEnding] = useState(false)
  // The interview is over and Ren is mentoring the candidate (the call is still live).
  const [debrief, setDebrief] = useState(false)
  // After the goodbye: talk it through with Ren, or read the report.
  const [choosing, setChoosing] = useState(false)
  const toReport = useRef(false)
  const choiceOffered = useRef(false)
  const debriefRef = useRef(false)
  // The "End the interview?" panel (in the page, not a browser pop-up, which some
  // browsers block or never show).
  const [confirmingEnd, setConfirmingEnd] = useState(false)
  useEffect(() => {
    if (!confirmingEnd) return
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && setConfirmingEnd(false)
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [confirmingEnd])
  const [now, setNow] = useState(Date.now())
  // Call layout: side panels and captions.
  // The problem always starts open: hiding it in one mock shouldn't hide it in the next.
  const [showProblem, setShowProblem] = useState(true)
  const [showChat, setShowChat] = useState(() => loadFlag('mock-ai:show-chat', false))
  const [captions, setCaptions] = useState(() => loadFlag('mock-ai:captions', true))

  const client = useRef<PipecatClient | null>(null)
  const renAudio = useRef<HTMLAudioElement>(null)
  const code = useRef('')
  const codeTimer = useRef<number | null>(null)
  const startedAt = useRef(Date.now())
  // A new interview's clock starts when Ren is ready, not during the pre-call check.
  const notStarted = useRef(false)
  const endedRef = useRef(false)
  const chatEnd = useRef<HTMLDivElement>(null)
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

  useEffect(() => {
    chatEnd.current?.scrollIntoView({ behavior: 'smooth', block: 'end' })
  }, [messages, interim])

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
      if (toReport.current && REPORTS_ENABLED) navigate(`/report/${sessionId}`)
    }
  }, [sessionId])

  const sendCode = useCallback(() => {
    if (codeTimer.current !== null) window.clearTimeout(codeTimer.current)
    codeTimer.current = null
    if (client.current?.connected) client.current.sendClientMessage('code', { code: code.current })
  }, [])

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
      await pc.connect({ webrtcRequestParams: { endpoint: callEndpoint(sessionId) } })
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

  function sendTyped() {
    const text = typed.trim()
    if (!text || !client.current?.connected) return
    sendCode()
    client.current.sendClientMessage('typed', { text })
    renTurnOpen.current = false
    youTurnOpen.current = false
    setMessages((m) => [...m, { role: 'candidate', text }])
    setTyped('')
    dlog('typed message sent', { chars: text.length })
  }

  function chooseFeedback(choice: 'debrief' | 'report') {
    dlog('feedback choice', { choice })
    setChoosing(false)
    toReport.current = choice === 'report'
    client.current?.sendClientMessage('feedback', { choice })
  }

  function endEarly() {
    setConfirmingEnd(false)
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

  // Clock.
  useEffect(() => {
    const id = window.setInterval(() => setNow(Date.now()), 1000)
    return () => window.clearInterval(id)
  }, [])

  function togglePanel(which: 'problem' | 'chat' | 'captions') {
    const [value, set, key] = {
      problem: [showProblem, setShowProblem, null],
      chat: [showChat, setShowChat, 'mock-ai:show-chat'],
      captions: [captions, setCaptions, 'mock-ai:captions'],
    }[which] as [boolean, (v: boolean) => void, string | null]
    set(!value)
    if (key) saveFlag(key, !value)
  }

  const onEditorMount: OnMount = () => {}

  if (error && !session) {
    return (
      <div className="center-page">
        <p className="notice error">{error}</p>
        <button onClick={() => navigate('/')}>Back</button>
      </div>
    )
  }
  if (!session) return <div className="center-page muted">Loading interview…</div>

  const elapsed = notStarted.current ? 0 : Math.min((now - startedAt.current) / 1000, session.interview_minutes * 60)
  const remaining = session.interview_minutes * 60 - elapsed
  const p = session.problem
  const rejoining = messages.length > 0
  const lastMsg = messages[messages.length - 1]
  const tail = (t: string, n = 180) => (t.length > n ? '…' + t.slice(t.length - n).replace(/^\S*\s/, '') : t)

  // One live line under the editor: Ren's words as she says them, then yours as you speak.
  let caption: { who: string; text: React.ReactNode } | null = null
  // Your own words while you speak are a rough draft that keeps changing, so the
  // caption shows only its last few words, dimmed; the transcript waits for the final text.
  if (interim) caption = { who: 'You', text: <span className="interim draft-words">{lastWords(interim, 8)}</span> }
  else if (lastMsg?.role === 'ai' && renTalking) caption = { who: 'Ren', text: tail(lastMsg.text) }
  else if (lastMsg?.role === 'candidate' && youTalking) caption = { who: 'You', text: tail(lastMsg.text, 160) }

  const statusLine = (
    <div className={`status ${mode}`}>
      {mode === 'connecting' && 'Connecting to Ren…'}
      {mode === 'live' && micError && <span className="mic-error">{micError}</span>}
      {mode === 'live' && !micError && ending && (debrief ? 'Finishing the debrief…' : 'Ending the interview…')}
      {mode === 'live' && !micError && !ending && !micOn && (TYPING_ENABLED ? 'You are muted. Unmute to talk, or type in the transcript panel.' : 'You are muted. Unmute to talk to Ren.')}
      {mode === 'live' && !micError && !ending && micOn && debrief && (
        <>
          <span className="rec-dot" /> Debrief: Ren is your mentor now. Ask anything about how it went.
        </>
      )}
      {mode === 'live' && !micError && !ending && micOn && !debrief && (
        <>
          <span className="rec-dot" /> Just talk. Ren waits while you think, and you can talk over her.
        </>
      )}
    </div>
  )

  const overlay =
    (mode === 'ready' || mode === 'connecting') && !rejoining && !debrief ? (
      <div className="overlay">
        <div className="join-card wide">
          <PreCallCheck
            languageName={session.language_name}
            joining={mode === 'connecting'}
            error={error}
            onJoin={() => void join()}
          />
        </div>
      </div>
    ) : mode === 'ready' || mode === 'connecting' || mode === 'dropped' ? (
      <div className="overlay">
        <div className="join-card">
          {mode === 'dropped' ? (
            <>
              <h2>You left the call</h2>
              <p className="muted">The interview is still open. Rejoin to carry on where you left off.</p>
            </>
          ) : (
            <>
              <h2>{debrief ? 'Rejoin the debrief?' : rejoining ? 'Rejoin the interview?' : 'Ready to join?'}</h2>
              <p className="muted">Ren, your interviewer, will talk with you like a real interview.</p>
              <ul>
                <li>Just talk. Pause to think as long as you need; Ren waits until you have finished.</li>
                <li>Talk over Ren to interrupt her.</li>
                <li>Your code is not run. Explain it and walk through examples.</li>
                <li>The browser will ask for microphone access. Headphones help.</li>
              </ul>
            </>
          )}
          {error && <p className="notice error small">{error}</p>}
          <div className="row">
            <button className="primary big" disabled={mode === 'connecting'} onClick={() => void join()}>
              {mode === 'connecting' ? 'Joining…' : debrief ? 'Rejoin debrief' : rejoining ? 'Rejoin interview' : 'Join interview'}
            </button>
          </div>
        </div>
      </div>
    ) : choosing && mode === 'live' ? (
      <div className="overlay">
        <div className="join-card" role="dialog" aria-labelledby="choice-title">
          <h2 id="choice-title">Nice work finishing the mock</h2>
          <p className="muted">How would you like your feedback?</p>
          <div className="choice-buttons">
            <button className="primary big" onClick={() => chooseFeedback('debrief')} autoFocus>
              Talk it through with Ren
              <span>Ren drops the interviewer role and talks it through with you as your mentor: how it came across, and what to practise.</span>
            </button>
            {REPORTS_ENABLED && (
              <button className="big" onClick={() => chooseFeedback('report')}>
                Read the report
                <span>The same feedback in writing, with scores and drills.</span>
              </button>
            )}
          </div>
        </div>
      </div>
    ) : confirmingEnd && mode === 'live' ? (
      <div className="overlay" onClick={() => setConfirmingEnd(false)}>
        <div className="join-card" role="dialog" aria-labelledby="end-title" onClick={(e) => e.stopPropagation()}>
          <h2 id="end-title">End the interview now?</h2>
          <p className="muted">
            Ren will say goodbye, then you can talk through your feedback with her
            {REPORTS_ENABLED && ' or read the written report'}. You cannot continue this interview afterwards.
          </p>
          <div className="row">
            <button className="danger big" onClick={endEarly} autoFocus>End interview</button>
            <button className="big" onClick={() => setConfirmingEnd(false)}>Keep going</button>
          </div>
        </div>
      </div>
    ) : mode === 'ended' ? (
      <div className="overlay">
        <div className="join-card">
          <h2>The interview is over</h2>
          {REPORTS_ENABLED ? (
            <button className="primary big" onClick={() => navigate(`/report/${sessionId}`)}>View my report</button>
          ) : (
            <>
              <p className="muted">Reports are turned off while testing (VITE_ENABLE_REPORTS).</p>
              <div className="row">
                <button className="primary big" onClick={() => navigate('/')}>New interview</button>
                <button className="big" onClick={() => togglePanel('chat')}>{showChat ? 'Hide transcript' : 'Show transcript'}</button>
              </div>
            </>
          )}
        </div>
      </div>
    ) : null

  return (
    <div className="call">
      <audio ref={renAudio} autoPlay />
      <header className="call-top">
        <button className="link" onClick={() => navigate('/')}>← Mock-AI</button>
        <div className="title">{p.title}</div>
        <div className="phases">
          {Object.entries(PHASE_LABELS).map(([key, label]) => (
            <span key={key} className={`phase ${key === phase && !debrief ? 'current' : ''}`}>{label}</span>
          ))}
          {debrief && <span className="phase current">Debrief</span>}
        </div>
        <div className={`clock ${remaining < 300 && !debrief ? 'warn' : ''}`}>{debrief ? 'Debrief' : formatClock(remaining)}</div>
      </header>

      <main className={`stage ${showProblem ? 'with-problem' : ''}`}>
        {showProblem && (
          <aside className="side problem">
            <div className="side-head">
              <span>Problem</span>
              <button className="link" onClick={() => togglePanel('problem')} aria-label="Hide problem">✕</button>
            </div>
            <div className="side-body">
              <div className="problem-meta">
                <span className={`badge ${p.difficulty}`}>{p.difficulty}</span>
                <span className="muted">{p.topic}</span>
              </div>
              <h2>{p.title}</h2>
              <p className="statement">{p.statement}</p>
              {p.examples.map((ex, i) => (
                <div key={i} className="example">
                  <div className="example-label">Example {i + 1}</div>
                  <pre>
                    <b>Input:</b> {ex.input}
                    {'\n'}
                    <b>Output:</b> {ex.output}
                    {ex.explanation ? `\n${ex.explanation}` : ''}
                  </pre>
                </div>
              ))}
              <div className="example-label">Constraints</div>
              <ul className="constraints">
                {p.constraints.map((c) => <li key={c}><code>{c}</code></li>)}
              </ul>
            </div>
          </aside>
        )}

        <section className="shared">
          <div className="pane-head">
            <span>{session.language_name} · shared editor</span>
            <span className="muted">Not compiled. Your interviewer reads it.</span>
          </div>
          <div className="editor-wrap">
            <Editor
              height="100%"
              defaultLanguage={session.language}
              defaultValue={session.code}
              theme="vs-dark"
              onMount={onEditorMount}
              onChange={(v) => {
                code.current = v ?? ''
                if (codeTimer.current !== null) window.clearTimeout(codeTimer.current)
                codeTimer.current = window.setTimeout(sendCode, CODE_SEND_DELAY_MS)
              }}
              options={{
                fontSize: 14,
                minimap: { enabled: false },
                scrollBeyondLastLine: false,
                tabSize: 4,
                readOnly: mode === 'ended' || debrief,
              }}
            />
            {overlay}
          </div>
        </section>

        <aside className="people">
          <div className={`tile ren ${renTalking ? 'talking' : ''}`}>
            <div className="avatar">R</div>
            <div className="tile-name">
              Ren <span className="muted">· {debrief ? 'mentor' : 'interviewer'}</span>
              {mode === 'connecting' && <span className="tile-state">joining…</span>}
            </div>
          </div>
          <div className={`tile you ${youTalking && micOn ? 'talking' : ''}`}>
            <div className="avatar you">You</div>
            <div className="tile-name">
              You {mode === 'live' && !micOn && <span className="muted">· muted</span>}
            </div>
          </div>

          {showChat && (
            <div className="chat-panel">
              <div className="side-head">
                <span>Transcript</span>
                <button className="link" onClick={() => togglePanel('chat')} aria-label="Hide transcript">✕</button>
              </div>
              <div className="messages">
                {messages.map((m, i) => (
                  <div key={i} className={`msg ${m.role}`}>
                    <div className="who">{m.role === 'ai' ? 'Ren' : 'You'}</div>
                    <div className="bubble">{m.text}</div>
                  </div>
                ))}
                {/* The words appear once they are final; the rough draft would be misleading here. */}
                {interim && (
                  <div className="msg candidate draft">
                    <div className="who">You</div>
                    <div className="bubble"><span className="speaking-dots" aria-label="speaking"><i /><i /><i /></span></div>
                  </div>
                )}
                <div ref={chatEnd} />
              </div>
              {mode === 'live' && TYPING_ENABLED && (
                <div className="composer-row">
                  <textarea
                    value={typed}
                    placeholder="Type a message to Ren…"
                    rows={2}
                    onChange={(e) => setTyped(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) {
                        e.preventDefault()
                        sendTyped()
                      }
                    }}
                  />
                  <button className="primary" disabled={!typed.trim()} onClick={sendTyped}>Send</button>
                </div>
              )}
            </div>
          )}
        </aside>
      </main>

      {error && mode === 'live' && <div className="notice error small">{error}</div>}

      {mode === 'live' && (
        <div className="caption-bar">
          {captions && caption && (
            <div className="caption">
              <span className="caption-who">{caption.who}:</span> {caption.text}
            </div>
          )}
          {statusLine}
        </div>
      )}

      <footer className="controls">
        <div className="controls-left muted">{formatClock(elapsed)} elapsed</div>
        <div className="controls-mid">
          <button className={`round ${micOn ? '' : 'off'}`} onClick={toggleMic} disabled={mode !== 'live'}
            title={micOn ? 'Mute' : 'Unmute'} aria-label="Microphone">
            {micOn ? <MicIcon /> : <MicOffIcon />}
          </button>
          <button className={`round ${captions ? 'active' : ''}`} onClick={() => togglePanel('captions')}
            title="Captions" aria-label="Captions">
            <CaptionsIcon />
          </button>
          <button className={`round ${showProblem ? 'active' : ''}`} onClick={() => togglePanel('problem')}
            title="Problem statement" aria-label="Problem">
            <DocIcon />
          </button>
          <button className={`round ${showChat ? 'active' : ''}`} onClick={() => togglePanel('chat')}
            title="Transcript and typing" aria-label="Transcript">
            <ChatIcon />
          </button>
          {mode !== 'ended' && debrief && (
            <button className="hangup" onClick={endEarly} disabled={ending} title="Finish the debrief" aria-label="Finish debrief">
              <HangUpIcon /> Finish debrief
            </button>
          )}
          {mode !== 'ended' && !debrief && (
            <button className="hangup" onClick={() => (mode === 'live' ? setConfirmingEnd(true) : endEarly())} disabled={ending} title="End the interview" aria-label="End interview">
              <HangUpIcon /> End
            </button>
          )}
        </div>
        <div className="controls-right" />
      </footer>
    </div>
  )
}
