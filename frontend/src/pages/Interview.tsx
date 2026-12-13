import { useEffect, useState } from 'react'
import { navigate } from '../App'
import CallControls, { type Panel } from '../components/interview/CallControls'
import CallHeader from '../components/interview/CallHeader'
import CallOverlay from '../components/interview/CallOverlay'
import CaptionBar from '../components/interview/CaptionBar'
import CodeEditor from '../components/interview/CodeEditor'
import ProblemPanel from '../components/interview/ProblemPanel'
import TranscriptPanel from '../components/interview/TranscriptPanel'
import { useInterviewCall } from '../hooks/useInterviewCall'
import { TYPING_ENABLED } from '../lib/features'
import { loadFlag, saveFlag } from '../lib/prefs'

/** Where a panel's on/off setting is remembered (the problem always starts open). */
const PANEL_KEYS: Record<Panel, string | null> = {
  problem: null,
  chat: 'mock-ai:show-chat',
  captions: 'mock-ai:captions',
}

/**
 * The interview page: the call (useInterviewCall) laid out as problem | editor | people,
 * with captions and controls. This file only puts the pieces together.
 */
export default function Interview({ sessionId }: { sessionId: string }) {
  const call = useInterviewCall(sessionId)
  const { session, mode, error, debrief } = call

  // The "End the interview?" panel (in the page, not a browser pop-up, which some
  // browsers block or never show).
  const [confirmingEnd, setConfirmingEnd] = useState(false)
  useEffect(() => {
    if (!confirmingEnd) return
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && setConfirmingEnd(false)
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [confirmingEnd])

  // Call layout: side panels and captions.
  const [shown, setShown] = useState<Record<Panel, boolean>>(() => ({
    problem: true, // hiding it in one mock shouldn't hide it in the next
    chat: loadFlag('mock-ai:show-chat', false),
    captions: loadFlag('mock-ai:captions', true),
  }))
  const toggle = (panel: Panel) => {
    const next = !shown[panel]
    setShown((s) => ({ ...s, [panel]: next }))
    const key = PANEL_KEYS[panel]
    if (key) saveFlag(key, next)
  }

  const endNow = () => {
    setConfirmingEnd(false)
    call.end()
  }

  if (error && !session) {
    return (
      <div className="center-page">
        <p className="notice error">{error}</p>
        <button onClick={() => navigate('/')}>Back</button>
      </div>
    )
  }
  if (!session) return <div className="center-page muted">Loading interview…</div>

  return (
    <div className="call">
      <audio ref={call.renAudio} autoPlay />
      <CallHeader
        title={session.problem.title}
        phase={call.phase}
        debrief={debrief}
        remaining={session.interview_minutes * 60 - call.elapsed}
      />

      <main className={`stage ${shown.problem ? 'with-problem' : ''}`}>
        {shown.problem && <ProblemPanel problem={session.problem} onHide={() => toggle('problem')} />}

        <CodeEditor
          languageName={session.language_name}
          language={session.language}
          initialCode={session.code}
          readOnly={mode === 'ended' || debrief}
          onChange={call.codeChanged}
          overlay={
            <CallOverlay
              call={call}
              sessionId={sessionId}
              confirmingEnd={confirmingEnd}
              onConfirmEnd={endNow}
              onCancelEnd={() => setConfirmingEnd(false)}
              showChat={shown.chat}
              onToggleChat={() => toggle('chat')}
            />
          }
        />

        <aside className="people">
          <div className={`tile ren ${call.renTalking ? 'talking' : ''}`}>
            <div className="avatar">R</div>
            <div className="tile-name">
              Ren <span className="muted">· {debrief ? 'mentor' : 'interviewer'}</span>
              {mode === 'connecting' && <span className="tile-state">joining…</span>}
            </div>
          </div>
          <div className={`tile you ${call.youTalking && call.micOn ? 'talking' : ''}`}>
            <div className="avatar you">You</div>
            <div className="tile-name">
              You {mode === 'live' && !call.micOn && <span className="muted">· muted</span>}
            </div>
          </div>

          {shown.chat && (
            <TranscriptPanel
              messages={call.messages}
              speaking={!!call.interim}
              canType={mode === 'live' && TYPING_ENABLED}
              onSend={call.sendTyped}
              onHide={() => toggle('chat')}
            />
          )}
        </aside>
      </main>

      {error && mode === 'live' && <div className="notice error small">{error}</div>}

      {mode === 'live' && <CaptionBar call={call} captions={shown.captions} />}

      <CallControls
        call={call}
        shown={shown}
        onToggle={toggle}
        onEnd={() => (mode === 'live' ? setConfirmingEnd(true) : call.end())}
      />
    </div>
  )
}
