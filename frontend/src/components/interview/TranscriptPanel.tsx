import { useEffect, useRef, useState } from 'react'
import type { ChatMessage } from '../../lib/transcript'

/** Everything said so far, and (when typing is on) a box to type to Ren. */
export default function TranscriptPanel({ messages, speaking, canType, onSend, onHide }: {
  messages: ChatMessage[]
  speaking: boolean
  canType: boolean
  onSend: (text: string) => boolean
  onHide: () => void
}) {
  const [typed, setTyped] = useState('')
  const end = useRef<HTMLDivElement>(null)

  useEffect(() => {
    end.current?.scrollIntoView({ behavior: 'smooth', block: 'end' })
  }, [messages, speaking])

  const send = () => {
    if (onSend(typed)) setTyped('')
  }

  return (
    <div className="chat-panel">
      <div className="side-head">
        <span>Transcript</span>
        <button className="link" onClick={onHide} aria-label="Hide transcript">✕</button>
      </div>
      <div className="messages">
        {messages.map((m, i) => (
          <div key={i} className={`msg ${m.role}`}>
            <div className="who">{m.role === 'ai' ? 'Ren' : 'You'}</div>
            <div className="bubble">{m.text}</div>
          </div>
        ))}
        {/* The words appear once they are final; the rough draft would be misleading here. */}
        {speaking && (
          <div className="msg candidate draft">
            <div className="who">You</div>
            <div className="bubble"><span className="speaking-dots" aria-label="speaking"><i /><i /><i /></span></div>
          </div>
        )}
        <div ref={end} />
      </div>
      {canType && (
        <div className="composer-row">
          <textarea
            value={typed}
            placeholder="Type a message to Ren…"
            rows={2}
            onChange={(e) => setTyped(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) {
                e.preventDefault()
                send()
              }
            }}
          />
          <button className="primary" disabled={!typed.trim()} onClick={send}>Send</button>
        </div>
      )}
    </div>
  )
}
