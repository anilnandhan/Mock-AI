import { navigate } from '../App'
import type { Me } from '../lib/api'
import { signOut } from '../lib/auth'

/** Who is signed in, with Sign out (and the admin page link for admins). */
export default function AccountBar({ me }: { me: Pick<Me, 'name' | 'email' | 'access'> }) {
  return (
    <div className="account-bar">
      <span className="muted">{me.name || me.email}</span>
      {me.access === 'admin' && (
        <button className="link" onClick={() => navigate('/admin')}>
          Admin
        </button>
      )}
      <button className="link" onClick={() => void signOut().then(() => navigate('/'))}>
        Sign out
      </button>
    </div>
  )
}
