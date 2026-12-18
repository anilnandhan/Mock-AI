import { useEffect, useState } from 'react'
import { useAuth } from './hooks/useAuth'
import { signOut } from './lib/auth'
import Admin from './pages/Admin'
import Home from './pages/Home'
import Interview from './pages/Interview'
import Report from './pages/Report'
import SignIn from './pages/SignIn'
import Waiting from './pages/Waiting'

type Route =
  | { page: 'home' }
  | { page: 'admin' }
  | { page: 'interview'; id: string }
  | { page: 'report'; id: string }

function parseHash(): Route {
  const [, page, id] = window.location.hash.replace(/^#/, '').split('/')
  if (page === 'interview' && id) return { page: 'interview', id }
  if (page === 'report' && id) return { page: 'report', id }
  if (page === 'admin') return { page: 'admin' }
  return { page: 'home' }
}

export function navigate(path: string) {
  window.location.hash = path
}

export default function App() {
  const [route, setRoute] = useState<Route>(parseHash)
  const { state, refresh } = useAuth()

  useEffect(() => {
    const onHash = () => setRoute(parseHash())
    window.addEventListener('hashchange', onHash)
    return () => window.removeEventListener('hashchange', onHash)
  }, [])

  if (state.status === 'loading')
    return (
      <div className="center-page">
        <div className="spinner" />
      </div>
    )
  if (state.status === 'signed_out') return <SignIn />
  if (state.status === 'error')
    return (
      <div className="center-page">
        <div className="notice error">{state.message}</div>
        <div className="row">
          <button onClick={() => void refresh()}>Try again</button>
          <button onClick={() => void signOut()}>Sign out</button>
        </div>
      </div>
    )

  const { me } = state
  if (me.access === 'waiting') return <Waiting me={me} onCheck={() => void refresh()} />
  if (route.page === 'interview') return <Interview key={route.id} sessionId={route.id} />
  if (route.page === 'report') return <Report key={route.id} sessionId={route.id} />
  if (route.page === 'admin' && me.access === 'admin') return <Admin me={me} />
  return <Home me={me} onChanged={refresh} />
}
