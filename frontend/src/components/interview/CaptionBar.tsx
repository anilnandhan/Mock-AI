import type { ReactNode } from 'react'
import type { InterviewCall } from '../../hooks/useInterviewCall'
import { TYPING_ENABLED } from '../../lib/features'
import { lastWords, tail } from '../../lib/transcript'

/** One live line under the editor (Ren's words as she says them, then yours), and the call status. */
export default function CaptionBar({ call, captions }: { call: InterviewCall; captions: boolean }) {
  const { messages, interim, renTalking, youTalking, micError, micOn, ending, debrief } = call
  const lastMsg = messages[messages.length - 1]

  let caption: { who: string; text: ReactNode } | null = null
  // Your own words while you speak are a rough draft that keeps changing, so the
  // caption shows only its last few words, dimmed; the transcript waits for the final text.
  if (interim) caption = { who: 'You', text: <span className="interim draft-words">{lastWords(interim, 8)}</span> }
  else if (lastMsg?.role === 'ai' && renTalking) caption = { who: 'Ren', text: tail(lastMsg.text) }
  else if (lastMsg?.role === 'candidate' && youTalking) caption = { who: 'You', text: tail(lastMsg.text, 160) }

  return (
    <div className="caption-bar">
      {captions && caption && (
        <div className="caption">
          <span className="caption-who">{caption.who}:</span> {caption.text}
        </div>
      )}
      <div className="status live">
        {micError && <span className="mic-error">{micError}</span>}
        {!micError && ending && (debrief ? 'Finishing the debrief…' : 'Ending the interview…')}
        {!micError && !ending && !micOn && (TYPING_ENABLED ? 'You are muted. Unmute to talk, or type in the transcript panel.' : 'You are muted. Unmute to talk to Ren.')}
        {!micError && !ending && micOn && debrief && (
          <>
            <span className="rec-dot" /> Debrief: Ren is your mentor now. Ask anything about how it went.
          </>
        )}
        {!micError && !ending && micOn && !debrief && (
          <>
            <span className="rec-dot" /> Just talk. Ren waits while you think, and you can talk over her.
          </>
        )}
      </div>
    </div>
  )
}
