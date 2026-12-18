import AccountBar from '../components/AccountBar'
import type { Me } from '../lib/api'

/** Signed in but not invited yet: the backend has saved them as an access request. */
export default function Waiting({ me, onCheck }: { me: Me; onCheck: () => void }) {
  return (
    <div className="center-page">
      <AccountBar me={me} />
      <h1>You're not on the beta list yet</h1>
      <p className="muted" style={{ maxWidth: 460 }}>
        You've asked to join as <b>{me.email}</b>. We'll let you know when you're in.
      </p>
      <button onClick={onCheck}>Check again</button>
    </div>
  )
}
