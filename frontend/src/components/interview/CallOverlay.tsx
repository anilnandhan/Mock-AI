import { navigate } from '../../App'
import { REPORTS_ENABLED } from '../../lib/features'
import type { InterviewCall } from '../../hooks/useInterviewCall'
import PreCallCheck from '../PreCallCheck'

/**
 * The card over the editor, when there is one: the pre-call check, (re)join, the
 * feedback choice after the goodbye, "End the interview?", or "The interview is over".
 */
export default function CallOverlay({ call, sessionId, confirmingEnd, onConfirmEnd, onCancelEnd, showChat, onToggleChat }: {
  call: InterviewCall
  sessionId: string
  confirmingEnd: boolean
  onConfirmEnd: () => void
  onCancelEnd: () => void
  showChat: boolean
  onToggleChat: () => void
}) {
  const { session, mode, debrief, error, choosing } = call
  if (!session) return null
  const rejoining = call.messages.length > 0

  if ((mode === 'ready' || mode === 'connecting') && !rejoining && !debrief) {
    return (
      <div className="overlay">
        <div className="join-card wide">
          <PreCallCheck
            languageName={session.language_name}
            joining={mode === 'connecting'}
            error={error}
            onJoin={() => void call.join()}
          />
        </div>
      </div>
    )
  }
  if (mode === 'ready' || mode === 'connecting' || mode === 'dropped') {
    return (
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
            <button className="primary big" disabled={mode === 'connecting'} onClick={() => void call.join()}>
              {mode === 'connecting' ? 'Joining…' : debrief ? 'Rejoin debrief' : rejoining ? 'Rejoin interview' : 'Join interview'}
            </button>
          </div>
        </div>
      </div>
    )
  }
  if (choosing && mode === 'live') {
    return (
      <div className="overlay">
        <div className="join-card" role="dialog" aria-labelledby="choice-title">
          <h2 id="choice-title">Nice work finishing the mock</h2>
          <p className="muted">How would you like your feedback?</p>
          <div className="choice-buttons">
            <button className="primary big" onClick={() => call.chooseFeedback('debrief')} autoFocus>
              Talk it through with Ren
              <span>Ren drops the interviewer role and talks it through with you as your mentor: how it came across, and what to practise.</span>
            </button>
            {REPORTS_ENABLED && (
              <button className="big" onClick={() => call.chooseFeedback('report')}>
                Read the report
                <span>The same feedback in writing, with scores and drills.</span>
              </button>
            )}
          </div>
        </div>
      </div>
    )
  }
  if (confirmingEnd && mode === 'live') {
    return (
      <div className="overlay" onClick={onCancelEnd}>
        <div className="join-card" role="dialog" aria-labelledby="end-title" onClick={(e) => e.stopPropagation()}>
          <h2 id="end-title">End the interview now?</h2>
          <p className="muted">
            Ren will say goodbye, then you can talk through your feedback with her
            {REPORTS_ENABLED && ' or read the written report'}. You cannot continue this interview afterwards.
          </p>
          <div className="row">
            <button className="danger big" onClick={onConfirmEnd} autoFocus>End interview</button>
            <button className="big" onClick={onCancelEnd}>Keep going</button>
          </div>
        </div>
      </div>
    )
  }
  if (mode === 'ended') {
    return (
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
                <button className="big" onClick={onToggleChat}>{showChat ? 'Hide transcript' : 'Show transcript'}</button>
              </div>
            </>
          )}
        </div>
      </div>
    )
  }
  return null
}
