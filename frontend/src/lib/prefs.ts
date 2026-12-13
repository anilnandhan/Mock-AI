/** On/off preferences remembered in this browser. */
export function loadFlag(key: string, fallback: boolean) {
  try {
    const v = localStorage.getItem(key)
    return v === null ? fallback : v !== 'off'
  } catch {
    return fallback
  }
}

export function saveFlag(key: string, on: boolean) {
  try {
    localStorage.setItem(key, on ? 'on' : 'off')
  } catch {
    /* private mode: the setting just isn't remembered */
  }
}
