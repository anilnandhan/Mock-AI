import { useState } from 'react'
import { SIGN_IN_PROBLEM, signIn } from '../lib/auth'

/** Signed out. (The full landing page comes in stage B; this is its sign-in part.) */
export default function SignIn() {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(SIGN_IN_PROBLEM)

  async function go() {
    setBusy(true)
    setError(null)
    try {
      await signIn()
    } catch (e) {
      const code = (e as { code?: string }).code
      // Closing the Google window is not an error worth showing.
      if (code !== 'auth/popup-closed-by-user' && code !== 'auth/cancelled-popup-request') {
        setError(code === 'auth/popup-blocked' ? 'Your browser blocked the sign-in window. Allow pop-ups and try again.' : (e as Error).message)
      }
      setBusy(false)
    }
  }

  return (
    <div className="center-page">
      <h1>Mock with Ren</h1>
      <p className="muted" style={{ maxWidth: 460 }}>
        A 45-minute mock coding interview, out loud, with Ren, an AI interviewer. The beta is invite-only.
      </p>
      {error && <div className="notice error">{error}</div>}
      <button className="primary big" disabled={busy || !!SIGN_IN_PROBLEM} onClick={go}>
        {busy ? 'Signing in…' : 'Sign in with Google'}
      </button>
    </div>
  )
}
