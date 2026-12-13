/** Building the call's transcript and captions from the words as they arrive. */

export type ChatMessage = { role: 'ai' | 'candidate'; text: string }

/** What Ren has said so far in one reply: each sentence as far as it has been spoken. */
export function spokenSoFar(segments: Map<number, string>): string {
  return [...segments.entries()]
    .sort(([a], [b]) => a - b)
    .map(([, text]) => text)
    .filter(Boolean)
    .join(' ')
}

/** The last n words, with an ellipsis when cut. */
export function lastWords(text: string, n: number): string {
  const words = text.trim().split(/\s+/)
  return (words.length > n ? '… ' : '') + words.slice(-n).join(' ')
}

/** The end of a long text (at most n characters, starting at a word), with an ellipsis when cut. */
export function tail(text: string, n = 180): string {
  return text.length > n ? '…' + text.slice(text.length - n).replace(/^\S*\s/, '') : text
}

/** Replace the last message if it has this role, otherwise add one. */
export function upsertLast(m: ChatMessage[], role: ChatMessage['role'], text: string, open: boolean): ChatMessage[] {
  const last = m[m.length - 1]
  if (open && last?.role === role) return last.text === text ? m : [...m.slice(0, -1), { role, text }]
  return [...m, { role, text }]
}
