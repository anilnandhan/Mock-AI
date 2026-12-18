/**
 * Google sign-in through Firebase. The backend checks the Firebase ID token on every request
 * (Authorization: Bearer …) and decides who is invited, so nothing here grants access by itself.
 *
 * Config comes from frontend/.env.local (VITE_FIREBASE_*); these are public identifiers, not secrets.
 */
import { initializeApp } from 'firebase/app'
import {
  GoogleAuthProvider,
  getAuth,
  onIdTokenChanged,
  signInWithPopup,
  signOut as firebaseSignOut,
  type User,
} from 'firebase/auth'

const config = {
  apiKey: import.meta.env.VITE_FIREBASE_API_KEY as string | undefined,
  authDomain: import.meta.env.VITE_FIREBASE_AUTH_DOMAIN as string | undefined,
  projectId: import.meta.env.VITE_FIREBASE_PROJECT_ID as string | undefined,
  appId: import.meta.env.VITE_FIREBASE_APP_ID as string | undefined,
}

/** Why sign-in can't work in this build (null when it can). */
export const SIGN_IN_PROBLEM =
  config.apiKey && config.authDomain && config.projectId
    ? null
    : 'Sign-in is not set up: the VITE_FIREBASE_* values are missing from frontend/.env.local.'

const auth = SIGN_IN_PROBLEM ? null : getAuth(initializeApp(config))

export type { User }

/** Calls back with the signed-in user (or null) now and whenever it changes. */
export function watchUser(callback: (user: User | null) => void): () => void {
  if (!auth) {
    callback(null)
    return () => {}
  }
  return onIdTokenChanged(auth, callback)
}

export async function signIn(): Promise<void> {
  if (!auth) throw new Error(SIGN_IN_PROBLEM ?? 'Sign-in is not set up')
  const provider = new GoogleAuthProvider()
  provider.setCustomParameters({ prompt: 'select_account' })
  await signInWithPopup(auth, provider)
}

export async function signOut(): Promise<void> {
  if (auth) await firebaseSignOut(auth)
}

/** A current ID token for the backend (Firebase refreshes it when it is close to expiring). */
export async function idToken(): Promise<string | null> {
  return auth?.currentUser ? auth.currentUser.getIdToken() : null
}

/** Headers that sign a request to the backend. */
export async function authHeaders(): Promise<Record<string, string>> {
  const token = await idToken()
  return token ? { Authorization: `Bearer ${token}` } : {}
}
