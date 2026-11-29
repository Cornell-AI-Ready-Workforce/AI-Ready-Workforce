import type { ResolvedTheme } from "@/lib/theme"

// The app side of the source frame bridge (architecture/source-html-v1.md
// § Bridge, H6). Authored scripts share the frame with the bridge script, so
// every frame message is untrusted input.

const MESSAGE_BYTES = 20 * 1024
const MESSAGES_PER_SECOND = 30
const ERRORS_PER_LOAD = 12
const QUOTE_CHARACTERS = 4000
// From insertion or reset to load: long enough for a 2 MB source on a slow laptop.
const LOAD_MS = 10_000
// From load to aiw:ready.
const CHALLENGE_MS = 2000
const RESETS = 2

const ERROR_KINDS = ["runtime", "promise", "resource", "blank"] as const
export type SourceFrameErrorKind = (typeof ERROR_KINDS)[number]

/** A box in frame pixels, as the frame reports it. */
export type FrameRect = { x: number; y: number; width: number; height: number }
/** A box in app viewport pixels. */
export type Box = { left: number; top: number; right: number; bottom: number }
/** Where the frame's content box starts, and the part of it on screen. */
export type FrameArea = { origin: { left: number; top: number }; visible: Box }

/** A validated selection in frame pixels: its bounding box and its first and last line boxes. */
export type FrameSelection = { quote: string; rect: FrameRect; firstLine: FrameRect; lastLine: FrameRect }

type FrameMessage =
  | { type: "aiw:ready"; nonce: string }
  | { type: "aiw:selection"; nonce: string; quote: string; rect: FrameRect; first_line: FrameRect; last_line: FrameRect }
  | { type: "aiw:selection-cleared"; nonce: string }
  | { type: "aiw:error"; nonce: string; kind: SourceFrameErrorKind }

// Each type's exact fields, sorted.
const FIELDS: Record<FrameMessage["type"], readonly string[]> = {
  "aiw:ready": ["nonce", "type"],
  "aiw:selection": ["first_line", "last_line", "nonce", "quote", "rect", "type"],
  "aiw:selection-cleared": ["nonce", "type"],
  "aiw:error": ["kind", "nonce", "type"],
}

function isPlainObject(value: unknown): value is Record<string, unknown> {
  if (value === null || typeof value !== "object") return false
  const prototype = Object.getPrototypeOf(value)
  return prototype === Object.prototype || prototype === null
}

function hasExactly(value: Record<string, unknown>, fields: readonly string[]): boolean {
  const keys = Object.keys(value).sort()
  return keys.length === fields.length && keys.every((key, index) => key === fields[index])
}

function isQuote(value: unknown): value is string {
  // A code point is at most two UTF-16 units, so the cheap bound comes first.
  return typeof value === "string" && value.length > 0 && value.length <= 2 * QUOTE_CHARACTERS
    && Array.from(value).length <= QUOTE_CHARACTERS
}

function isFrameRect(value: unknown): value is FrameRect {
  return isPlainObject(value) && hasExactly(value, ["height", "width", "x", "y"])
    && [value.x, value.y, value.width, value.height].every(Number.isFinite)
}

function isErrorKind(value: unknown): value is SourceFrameErrorKind {
  return ERROR_KINDS.some((kind) => kind === value)
}

/** The message when it is a known frame message with exactly its fields, within 20 KB; else null. */
export function parseFrameMessage(data: unknown): FrameMessage | null {
  if (!isPlainObject(data) || typeof data.type !== "string" || !Object.hasOwn(FIELDS, data.type)) return null
  const type = data.type as FrameMessage["type"]
  if (!hasExactly(data, FIELDS[type]) || typeof data.nonce !== "string") return null
  if (type === "aiw:selection" && !(isQuote(data.quote) && [data.rect, data.first_line, data.last_line].every(isFrameRect))) {
    return null
  }
  if (type === "aiw:error" && !isErrorKind(data.kind)) return null
  if (new TextEncoder().encode(JSON.stringify(data)).length > MESSAGE_BYTES) return null
  return data as FrameMessage
}

/** The frame-pixel rect in viewport pixels, clipped to the frame's visible area; null when nothing remains. */
export function clipFrameRect(rect: FrameRect, area: FrameArea): Box | null {
  const left = Math.max(area.origin.left + rect.x, area.visible.left)
  const top = Math.max(area.origin.top + rect.y, area.visible.top)
  const right = Math.min(area.origin.left + rect.x + rect.width, area.visible.right)
  const bottom = Math.min(area.origin.top + rect.y + rect.height, area.visible.bottom)
  return right > left && bottom > top ? { left, top, right, bottom } : null
}

/** What the bridge needs from the mounted frame. */
export type SourceFrameHost = {
  frameWindow: () => Window | null
  theme: () => ResolvedTheme
  // Sets srcdoc to the stored source again.
  reset: () => void
  // The challenge failed after two resets.
  unavailable: () => void
  // A validated selection; null removes the toolbar.
  selection: (selection: FrameSelection | null) => void
  // An accepted error kind and how many this load has sent (1-12).
  error: (kind: SourceFrameErrorKind, count: number) => void
}

export type SourceFrameBridge = ReturnType<typeof createSourceFrameBridge>

/**
 * One frame element's bridge state across its loads. The host attaches while
 * the element is mounted. A detach keeps the phase, the nonce and the absolute
 * deadline, so a host change (new callbacks) or a hidden Activity resumes the
 * same attempt with its remaining time instead of postponing a failure.
 */
export function createSourceFrameBridge() {
  let host: SourceFrameHost | null = null
  // loading: inserted or reset, before load; waiting: aiw:hello sent; ready: aiw:ready accepted.
  let phase: "loading" | "waiting" | "ready" | "unavailable" = "loading"
  let deadline: number | null = null
  let nonce = ""
  // Failed attempts on this frame and source, an accepted aiw:ready included:
  // a source that answers and then navigates away fails again on each load.
  // Only a Reload or a new source (a new bridge) starts the count again.
  let resets = 0
  let errors = 0
  // The theme the frame last received.
  let theme: ResolvedTheme | null = null
  let timer: ReturnType<typeof setTimeout> | undefined
  const received: number[] = []

  const post = (message: object) => host?.frameWindow()?.postMessage(message, "*")
  const stopTimer = () => {
    clearTimeout(timer)
    timer = undefined
  }
  const startTimer = () => {
    stopTimer()
    if (host && deadline !== null) timer = setTimeout(expire, Math.max(0, deadline - Date.now()))
  }
  // A failed attempt: no load, or no aiw:ready, before the deadline.
  function expire() {
    timer = undefined
    if (!host || (phase !== "loading" && phase !== "waiting")) return
    if (resets >= RESETS) {
      phase = "unavailable"
      deadline = null
      host.unavailable()
      return
    }
    resets += 1
    phase = "loading"
    deadline = Date.now() + LOAD_MS
    host.reset()
    startTimer()
  }
  const sendTheme = (next: ResolvedTheme) => {
    theme = next
    post({ type: "aiw:theme", theme })
  }
  const withinRate = () => {
    const now = Date.now()
    while (received.length > 0 && now - received[0] >= 1000) received.shift()
    if (received.length >= MESSAGES_PER_SECOND) return false
    received.push(now)
    return true
  }

  return {
    attach(next: SourceFrameHost): () => void {
      host = next
      // The first attachment is the frame's insertion: the load clock starts.
      if (phase === "loading" && deadline === null) deadline = Date.now() + LOAD_MS
      // aiw:ready may have come while detached; the frame answers the same nonce again.
      if (phase === "waiting") post({ type: "aiw:hello", nonce })
      // A theme change while detached never reached the frame.
      if (phase === "ready" && next.theme() !== theme) sendTheme(next.theme())
      startTimer()
      return () => {
        if (host !== next) return
        host = null
        stopTimer()
      }
    },
    attached: () => host !== null,
    load() {
      if (phase === "unavailable") return
      errors = 0
      phase = "waiting"
      // A new nonce on every load, so a message from an earlier load is dropped.
      nonce = crypto.randomUUID()
      deadline = Date.now() + CHALLENGE_MS
      // Detached: the next attach sends aiw:hello and starts the timer.
      if (!host) return
      host.selection(null)
      post({ type: "aiw:hello", nonce })
      startTimer()
    },
    receive(event: Pick<MessageEvent, "source" | "origin" | "data">) {
      const frameWindow = host?.frameWindow()
      if (!host || !frameWindow || event.source !== frameWindow || event.origin !== "null") return
      if (!withinRate()) return
      const message = parseFrameMessage(event.data)
      if (!message) return
      if (phase === "waiting") {
        if (message.type !== "aiw:ready" || message.nonce !== nonce) return
        stopTimer()
        phase = "ready"
        deadline = null
        sendTheme(host.theme())
        return
      }
      if (phase !== "ready" || message.nonce !== nonce) return
      if (message.type === "aiw:selection") {
        const { quote, rect, first_line: firstLine, last_line: lastLine } = message
        host.selection({ quote, rect, firstLine, lastLine })
      } else if (message.type === "aiw:selection-cleared") host.selection(null)
      else if (message.type === "aiw:error" && errors < ERRORS_PER_LOAD) {
        errors += 1
        host.error(message.kind, errors)
      }
    },
    themeChanged() {
      if (!host) return
      const next = host.theme()
      if (next === theme) return
      host.selection(null)
      if (phase === "ready") sendTheme(next)
    },
  }
}
