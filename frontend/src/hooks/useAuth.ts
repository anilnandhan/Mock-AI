import { useCallback, useEffect, useState } from 'react'
import { api, type Me } from '../lib/api'
import { watchUser, type User } from '../lib/auth'

export type AuthState =
  | { status: 'loading' }
  | { status: 'signed_out' }
  | { status: 'error'; message: string } // signed in with Google, but the backend can't be asked
  | { status: 'ready'; user: User; me: Me }

/** The backend's answer to /api/me, for the user it was asked about. */
type Answer = { uid: string; me: Me | null; error: string | null }

/** Who is signed in (Firebase) and what the backend says they can do (/api/me). */
export function useAuth() {
  const [user, setUser] = useState<User | null | undefined>(undefined)
  const [answer, setAnswer] = useState<Answer | null>(null)

  useEffect(() => watchUser(setUser), [])

  const uid = user?.uid ?? null
  const refresh = useCallback(async () => {
    if (!uid) return
    try {
      setAnswer({ uid, me: await api.me(), error: null })
    } catch (e) {
      setAnswer({ uid, me: null, error: (e as Error).message })
    }
  }, [uid])

  useEffect(() => {
    void refresh()
  }, [refresh])

  // An answer about someone else (just after switching accounts) doesn't count.
  const mine = answer && answer.uid === uid ? answer : null
  let state: AuthState
  if (user === undefined) state = { status: 'loading' }
  else if (user === null) state = { status: 'signed_out' }
  else if (mine?.error) state = { status: 'error', message: mine.error }
  else if (!mine?.me) state = { status: 'loading' }
  else state = { status: 'ready', user, me: mine.me }
  return { state, refresh }
}
