export const THEME_STORAGE_KEY = "aiw-theme"

export const THEME_PREFERENCES = ["light", "dark", "system"] as const

export type ThemePreference = (typeof THEME_PREFERENCES)[number]
export type ResolvedTheme = Exclude<ThemePreference, "system">

const DARK_MODE_QUERY = "(prefers-color-scheme: dark)"
const subscribers = new Set<() => void>()

export const THEME_BOOTSTRAP_SCRIPT = `(()=>{let s;try{s=localStorage.getItem("${THEME_STORAGE_KEY}")}catch{}const r=document.documentElement,p=s==="light"||s==="dark"||s==="system"?s:"system",d=p==="dark"||(p==="system"&&matchMedia("${DARK_MODE_QUERY}").matches);r.classList.toggle("dark",d);r.dataset.theme=d?"dark":"light";r.style.colorScheme=d?"dark":"light"})()`

export function isThemePreference(value: unknown): value is ThemePreference {
  return typeof value === "string" && THEME_PREFERENCES.includes(value as ThemePreference)
}

export function readThemePreference(storage: Pick<Storage, "getItem"> = window.localStorage): ThemePreference {
  try {
    const stored = storage.getItem(THEME_STORAGE_KEY)
    return isThemePreference(stored) ? stored : "system"
  } catch {
    return "system"
  }
}

export function resolveTheme(preference: ThemePreference, systemDark: boolean): ResolvedTheme {
  return preference === "system" ? (systemDark ? "dark" : "light") : preference
}

function preferredColorScheme(): MediaQueryList {
  return window.matchMedia(DARK_MODE_QUERY)
}

export function applyThemePreference(
  preference: ThemePreference,
  media: MediaQueryList = preferredColorScheme(),
): ResolvedTheme {
  const resolved = resolveTheme(preference, media.matches)
  const root = document.documentElement
  root.classList.toggle("dark", resolved === "dark")
  root.dataset.theme = resolved
  root.style.colorScheme = resolved
  return resolved
}

export function setThemePreference(
  preference: ThemePreference,
  media: MediaQueryList = preferredColorScheme(),
): void {
  window.localStorage.setItem(THEME_STORAGE_KEY, preference)
  applyThemePreference(preference, media)
  subscribers.forEach((subscriber) => subscriber())
}

export function themeSnapshot(media: MediaQueryList = preferredColorScheme()): string {
  const preference = readThemePreference()
  return `${preference}:${resolveTheme(preference, media.matches)}`
}

export function subscribeToThemeChanges(
  subscriber: () => void,
  media: MediaQueryList = preferredColorScheme(),
): () => void {
  function handleSystemChange(): void {
    const preference = readThemePreference()
    if (preference === "system") applyThemePreference(preference, media)
    subscriber()
  }

  function handleStorage(event: StorageEvent): void {
    if (event.key !== null && event.key !== THEME_STORAGE_KEY) return
    applyThemePreference(readThemePreference(), media)
    subscriber()
  }

  applyThemePreference(readThemePreference(), media)
  subscribers.add(subscriber)
  media.addEventListener("change", handleSystemChange)
  window.addEventListener("storage", handleStorage)
  return () => {
    subscribers.delete(subscriber)
    media.removeEventListener("change", handleSystemChange)
    window.removeEventListener("storage", handleStorage)
  }
}
