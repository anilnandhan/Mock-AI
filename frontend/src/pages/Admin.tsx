import { useCallback, useEffect, useState } from 'react'
import { navigate } from '../App'
import AccountBar from '../components/AccountBar'
import { api, type Invites, type Me } from '../lib/api'

function when(iso: string): string {
  const d = new Date(iso.endsWith('Z') || iso.includes('+') ? iso : iso + 'Z')
  return d.toLocaleString(undefined, { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })
}

/** Admins only: who can use the beta. (Testers, feedback answers and cost come in stage E.) */
export default function Admin({ me }: { me: Me }) {
  const [data, setData] = useState<Invites | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [email, setEmail] = useState('')
  const [busy, setBusy] = useState<string | null>(null)

  const load = useCallback(() => {
    api.invites().then(setData).catch((e) => setError((e as Error).message))
  }, [])
  useEffect(load, [load])

  async function act(key: string, fn: () => Promise<void>) {
    setBusy(key)
    setError(null)
    try {
      await fn()
      load()
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(null)
    }
  }

  function add(e: React.FormEvent) {
    e.preventDefault()
    const value = email.trim()
    if (!value) return
    void act('add', async () => {
      await api.invite(value)
      setEmail('')
    })
  }

  return (
    <div className="home admin">
      <AccountBar me={me} />
      <header className="home-header">
        <button className="link" onClick={() => navigate('/')}>
          ← Home
        </button>
        <h1>Beta access</h1>
        <p>
          Anyone can sign in with Google; only invited emails can start a mock. People who sign in without an invite
          appear under Requests.
        </p>
      </header>
      {error && <div className="notice error">{error}</div>}
      {data === null && !error && <p className="muted">Loading…</p>}

      {data && (
        <>
          <section className="admin-section">
            <h2>
              Requests <span className="muted">{data.requests.length}</span>
            </h2>
            {data.requests.length === 0 && <p className="muted">No one is waiting.</p>}
            {data.requests.map((r) => (
              <div key={r.email} className="admin-row">
                <div>
                  <div>{r.name || r.email}</div>
                  <div className="muted small">
                    {r.name && `${r.email} · `}asked {when(r.first_at)}
                    {r.last_at !== r.first_at && `, last tried ${when(r.last_at)}`}
                  </div>
                </div>
                <div className="row">
                  <button disabled={busy !== null} onClick={() => act(`dismiss:${r.email}`, () => api.dismissRequest(r.email))}>
                    Dismiss
                  </button>
                  <button className="primary" disabled={busy !== null} onClick={() => act(`approve:${r.email}`, () => api.invite(r.email))}>
                    {busy === `approve:${r.email}` ? 'Approving…' : 'Approve'}
                  </button>
                </div>
              </div>
            ))}
          </section>

          <section className="admin-section">
            <h2>
              Invited <span className="muted">{data.invited.length}</span>
            </h2>
            <form className="admin-add" onSubmit={add}>
              <input
                type="email"
                placeholder="someone@example.com"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                aria-label="Email to invite"
              />
              <button className="primary" type="submit" disabled={busy !== null || !email.trim()}>
                {busy === 'add' ? 'Inviting…' : 'Invite'}
              </button>
            </form>
            {data.invited.length === 0 && <p className="muted">No one invited yet.</p>}
            {data.invited.map((i) => (
              <div key={i.email} className="admin-row">
                <div>
                  <div>{i.name || i.email}</div>
                  <div className="muted small">
                    {i.name && `${i.email} · `}
                    {i.signed_in ? `${i.mocks} mock${i.mocks === 1 ? '' : 's'}` : 'not signed in yet'} · invited{' '}
                    {when(i.at)}
                  </div>
                </div>
                <button
                  className="danger"
                  disabled={busy !== null}
                  onClick={() => {
                    if (window.confirm(`Remove ${i.email}? They won't be able to start another mock.`))
                      void act(`remove:${i.email}`, () => api.uninvite(i.email))
                  }}
                >
                  Remove
                </button>
              </div>
            ))}
          </section>

          <p className="muted small">
            Admins (always allowed, no daily limit): {data.admins.join(', ') || 'none set'} · sign-up: {data.signup_mode}
          </p>
        </>
      )}
    </div>
  )
}
