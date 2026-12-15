/**
 * Feature switches, set in frontend/.env.local (restart `npm run dev` after changing).
 *
 * Feedback after the interview (the report and Ren's debrief) is switched on the backend
 * (FEEDBACK_ENABLED); the pages read it from the session.
 */

/**
 * The interview is spoken, like a real one, so there is no box for typing to Ren.
 * VITE_ENABLE_TYPING=true brings it back for testing without a microphone.
 */
export const TYPING_ENABLED = import.meta.env.VITE_ENABLE_TYPING === 'true'
