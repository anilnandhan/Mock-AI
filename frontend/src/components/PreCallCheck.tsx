import { useEffect, useRef, useState } from 'react'
import { dlog } from '../lib/debug'
import { TYPING_ENABLED } from '../lib/features'

/**
 * The check before every new mock, so Ren can hear you and you can hear Ren:
 *
 *   1. Microphone: allowed, and which one.
 *   2. Say a sentence: your voice reaches the mic (a level check, done in the browser).
 *   3. Ren's voice: play a short line and confirm you heard it.
 *
 * Headphones or speakers both work (echo cancellation is on), so that is a tip, not a check.
 * Join stays off until 1 and 2 pass. The mic is released before joining, so the
 * call can take it.
 */

type MicState = 'asking' | 'ok' | 'denied' | 'missing'
type VoiceState = 'idle' | 'loading' | 'playing' | 'played' | 'heard' | 'not-heard' | 'error'

// Built-in laptop mics with noise suppression read low: normal speech is often
// only 0.1-0.3 on this scale, while a quiet room sits below 0.05.
const SPEECH_LEVEL = 0.1 // mic level (0-1) that counts as talking
const SPEECH_NEEDED_MS = 600 // this much talking passes the check

export default function PreCallCheck({
  languageName,
  joining,
  error,
  onJoin,
}: {
  languageName: string
  joining: boolean
  error: string | null
  onJoin: () => void
}) {
  const [mic, setMic] = useState<MicState>('asking')
  const [micName, setMicName] = useState('')
  const [level, setLevel] = useState(0)
  const [spokenMs, setSpokenMs] = useState(0)
  const [voice, setVoice] = useState<VoiceState>('idle')
  const [attempt, setAttempt] = useState(0)

  const stream = useRef<MediaStream | null>(null)
  const audioCtx = useRef<AudioContext | null>(null)
  const sample = useRef<HTMLAudioElement | null>(null)
  const heard = spokenMs >= SPEECH_NEEDED_MS

  function release() {
    stream.current?.getTracks().forEach((t) => t.stop())
    stream.current = null
    void audioCtx.current?.close().catch(() => {})
    audioCtx.current = null
  }

  // Ask for the mic and watch its level.
  useEffect(() => {
    let frame = 0
    let cancelled = false
    setMic('asking')
    ;(async () => {
      let s: MediaStream
      try {
        s = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } })
      } catch (e) {
        const name = (e as DOMException).name
        dlog('pre-call: mic refused', { name }, 'warn')
        if (!cancelled) setMic(name === 'NotFoundError' ? 'missing' : 'denied')
        return
      }
      if (cancelled) {
        s.getTracks().forEach((t) => t.stop())
        return
      }
      stream.current = s
      const track = s.getAudioTracks()[0]
      setMicName(track?.label || 'Default microphone')
      setMic('ok')
      dlog('pre-call: mic ok', { device: track?.label })
      const ctx = new AudioContext()
      audioCtx.current = ctx
      const analyser = ctx.createAnalyser()
      analyser.fftSize = 1024
      ctx.createMediaStreamSource(s).connect(analyser)
      const data = new Float32Array(analyser.fftSize)
      let last = performance.now()
      let peak = 0
      const startedAt = last
      let peakLogged = false
      const tick = (now: number) => {
        analyser.getFloatTimeDomainData(data)
        let sum = 0
        for (const v of data) sum += v * v
        const lvl = Math.min(1, Math.sqrt(sum / data.length) * 8)
        peak = Math.max(peak, lvl)
        setLevel(lvl)
        const step = Math.min(now - last, 100) // a stalled frame doesn't count as talking
        if (lvl > SPEECH_LEVEL) setSpokenMs((ms) => Math.min(SPEECH_NEEDED_MS, ms + step))
        last = now
        if (!peakLogged && now - startedAt > 10_000) {
          peakLogged = true // for tuning the threshold to real mics
          dlog('pre-call: mic level after 10s', { peak: Math.round(peak * 100) / 100, threshold: SPEECH_LEVEL })
        }
        frame = requestAnimationFrame(tick)
      }
      frame = requestAnimationFrame(tick)
    })()
    return () => {
      cancelled = true
      cancelAnimationFrame(frame)
      release()
    }
  }, [attempt])

  useEffect(() => {
    if (heard) dlog('pre-call: speech heard')
  }, [heard])

  useEffect(() => () => sample.current?.pause(), [])

  async function playRen() {
    setVoice('loading')
    try {
      const audio = sample.current ?? new Audio('/api/voice-sample')
      sample.current = audio
      audio.currentTime = 0
      audio.onended = () => setVoice((v) => (v === 'playing' ? 'played' : v))
      await audio.play()
      setVoice('playing')
    } catch (e) {
      dlog('pre-call: could not play Ren', { message: String(e) }, 'warn')
      setVoice('error')
    }
  }

  function join() {
    sample.current?.pause()
    release() // let the call take the mic
    dlog('pre-call: joining', { heard, voice })
    onJoin()
  }

  const bars = 12
  const lit = Math.round(level * bars)

  return (
    <div className="precheck">
      <h2>Quick check before you start</h2>
      <p className="muted">So Ren can hear you, and you can hear her. It takes about 20 seconds.</p>

      <ol className="checks">
        <li className={`check ${mic === 'ok' ? 'pass' : mic === 'asking' ? '' : 'fail'}`}>
          <span className="check-dot" aria-hidden="true">{mic === 'ok' ? '✓' : mic === 'asking' ? '…' : '!'}</span>
          <div className="check-body">
            <b>Microphone</b>
            <span className="muted small">
              {mic === 'ok' && micName}
              {mic === 'asking' && 'Allow microphone access when your browser asks.'}
              {mic === 'denied' && 'Microphone access is blocked. Allow it in the address bar, then try again.'}
              {mic === 'missing' && 'No microphone found. Plug one in, then try again.'}
            </span>
          </div>
          {mic === 'ok' ? (
            <span className="level" aria-label={`Mic level ${Math.round(level * 100)} percent`}>
              {Array.from({ length: bars }, (_, i) => <i key={i} className={i < lit ? 'on' : ''} />)}
            </span>
          ) : mic !== 'asking' ? (
            <button className="small" onClick={() => setAttempt((a) => a + 1)}>Try again</button>
          ) : null}
        </li>

        <li className={`check ${heard ? 'pass' : ''} ${mic !== 'ok' ? 'off' : ''}`}>
          <span className="check-dot" aria-hidden="true">{heard ? '✓' : '2'}</span>
          <div className="check-body">
            <b>Say “I'm ready for my interview”</b>
            <span className="muted small">
              {heard
                ? 'We can hear you.'
                : mic !== 'ok'
                  ? 'Waiting for the microphone.'
                  : spokenMs > 0
                    ? 'Keep going…'
                    : 'Speak at your normal volume.'}
            </span>
          </div>
          {mic === 'ok' && !heard && (
            <span className="speech-progress" aria-label={`${Math.round((spokenMs / SPEECH_NEEDED_MS) * 100)} percent heard`}>
              <i style={{ width: `${(spokenMs / SPEECH_NEEDED_MS) * 100}%` }} />
            </span>
          )}
        </li>

        <li className={`check ${voice === 'heard' ? 'pass' : voice === 'not-heard' || voice === 'error' ? 'warn' : ''}`}>
          <span className="check-dot" aria-hidden="true">{voice === 'heard' ? '✓' : voice === 'not-heard' || voice === 'error' ? '!' : '3'}</span>
          <div className="check-body">
            <b>Ren's voice</b>
            <span className="muted small">
              {voice === 'idle' && 'Play a short line to check your speakers or headphones.'}
              {voice === 'loading' && 'Loading…'}
              {voice === 'playing' && 'Playing…'}
              {voice === 'played' && 'Did you hear Ren?'}
              {voice === 'heard' && 'You can hear Ren.'}
              {voice === 'not-heard' && 'Check your volume and output device, then play it again.'}
              {voice === 'error' && "Couldn't play Ren's voice. Check that the backend is running."}
            </span>
          </div>
          {voice === 'played' ? (
            <span className="row">
              <button className="small" onClick={() => setVoice('heard')}>Yes</button>
              <button className="small" onClick={() => setVoice('not-heard')}>No</button>
            </span>
          ) : (
            <button className="small" disabled={voice === 'loading' || voice === 'playing'} onClick={() => void playRen()}>
              {voice === 'idle' ? 'Play' : 'Play again'}
            </button>
          )}
        </li>

      </ol>

      <ul className="tips muted small">
        <li>You'll code in {languageName}. The code is never run: explain it and walk through examples.</li>
        <li>Pause to think as long as you need. Talk over Ren to interrupt her.</li>
        <li>Headphones or speakers both work.</li>
      </ul>

      {error && <p className="notice error small">{error}</p>}
      <div className="row">
        <button className="primary big" disabled={!heard || joining} onClick={join}>
          {joining ? 'Joining…' : 'Join interview'}
        </button>
        {!heard && <span className="muted small">{mic === 'ok' ? 'Say the sentence to continue.' : 'Allow your microphone to continue.'}</span>}
        {TYPING_ENABLED && !heard && (
          <button className="link small" onClick={join}>Skip the check (testing)</button>
        )}
      </div>
    </div>
  )
}
