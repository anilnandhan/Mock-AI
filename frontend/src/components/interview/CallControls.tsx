import type { InterviewCall } from '../../hooks/useInterviewCall'
import { formatClock } from '../../lib/api'
import { CaptionsIcon, ChatIcon, DocIcon, HangUpIcon, MicIcon, MicOffIcon } from '../Icons'

export type Panel = 'problem' | 'chat' | 'captions'

/** The bottom bar: time elapsed, mic, panel toggles, and End / Finish debrief. */
export default function CallControls({ call, shown, onToggle, onEnd }: {
  call: InterviewCall
  shown: Record<Panel, boolean>
  onToggle: (panel: Panel) => void
  onEnd: () => void
}) {
  const { mode, micOn, debrief, ending, elapsed } = call
  return (
    <footer className="controls">
      <div className="controls-left muted">{formatClock(elapsed)} elapsed</div>
      <div className="controls-mid">
        <button className={`round ${micOn ? '' : 'off'}`} onClick={call.toggleMic} disabled={mode !== 'live'}
          title={micOn ? 'Mute' : 'Unmute'} aria-label="Microphone">
          {micOn ? <MicIcon /> : <MicOffIcon />}
        </button>
        <button className={`round ${shown.captions ? 'active' : ''}`} onClick={() => onToggle('captions')}
          title="Captions" aria-label="Captions">
          <CaptionsIcon />
        </button>
        <button className={`round ${shown.problem ? 'active' : ''}`} onClick={() => onToggle('problem')}
          title="Problem statement" aria-label="Problem">
          <DocIcon />
        </button>
        <button className={`round ${shown.chat ? 'active' : ''}`} onClick={() => onToggle('chat')}
          title="Transcript and typing" aria-label="Transcript">
          <ChatIcon />
        </button>
        {mode !== 'ended' && debrief && (
          <button className="hangup" onClick={call.end} disabled={ending} title="Finish the debrief" aria-label="Finish debrief">
            <HangUpIcon /> Finish debrief
          </button>
        )}
        {mode !== 'ended' && !debrief && (
          <button className="hangup" onClick={onEnd} disabled={ending} title="End the interview" aria-label="End interview">
            <HangUpIcon /> End
          </button>
        )}
      </div>
      <div className="controls-right" />
    </footer>
  )
}
