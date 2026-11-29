// The tour spotlight's geometry: the lit box, the halo around it, a floating
// card's own corners, and the ring on one control inside the anchor. Its own
// module because cowork-tour.tsx may not grow (file-size baseline).

export type AnchorBox = { left: number; top: number; width: number; height: number }
// A floating card's computed corners, copied onto the cut-out and its ring.
export type CardCorners = {
  borderTopLeftRadius: string
  borderTopRightRadius: string
  borderBottomRightRadius: string
  borderBottomLeftRadius: string
  cornerShape: string
}
export type Spotlight = { spot: AnchorBox; ring: AnchorBox | null; corners: CardCorners | null }

// Halo left around the anchor inside the spotlight, trimmed on any side where a
// neighbour sits closer than this.
const SPOTLIGHT_PADDING = 8
const NO_BOX: AnchorBox = { left: 0, top: 0, width: 0, height: 0 }
const NO_HALO = { top: 0, right: 0, bottom: 0, left: 0 }
// The workspace marks its floating cards (L609) with this attribute.
const CARD_SELECTOR = "[data-cowork-tour-card]"

// The visible part of the anchor: its own box intersected with every scrolling
// ancestor's box. An anchor inside a scroll region (the task brief, the source
// list) is taller than what the panel shows, and a cut-out sized to the whole
// element would run past the panel edge into whatever sits below it.
function visibleAnchorRect(element: HTMLElement): AnchorBox {
  const rect = element.getBoundingClientRect()
  let left = rect.left
  let top = rect.top
  let right = rect.right
  let bottom = rect.bottom
  for (let ancestor = element.parentElement; ancestor; ancestor = ancestor.parentElement) {
    const { overflowX, overflowY } = getComputedStyle(ancestor)
    const clipsX = overflowX !== "visible" && overflowX !== ""
    const clipsY = overflowY !== "visible" && overflowY !== ""
    if (!clipsX && !clipsY) continue
    const box = ancestor.getBoundingClientRect()
    if (clipsX) {
      left = Math.max(left, box.left)
      right = Math.min(right, box.right)
    }
    if (clipsY) {
      top = Math.max(top, box.top)
      bottom = Math.min(bottom, box.bottom)
    }
  }
  return { left, top, width: Math.max(0, right - left), height: Math.max(0, bottom - top) }
}

const spans = (start: number, end: number, otherStart: number, otherEnd: number) =>
  otherStart < end && otherEnd > start

// The halo per side. Each side's strip covers only the anchor's own extent on
// the other axis, so a diagonal neighbour — which no side actually faces —
// cannot collapse one.
function haloPadding(
  rect: AnchorBox,
  avoid: readonly HTMLElement[],
): { top: number; right: number; bottom: number; left: number } {
  const rectRight = rect.left + rect.width
  const rectBottom = rect.top + rect.height
  const halo = {
    top: SPOTLIGHT_PADDING,
    right: SPOTLIGHT_PADDING,
    bottom: SPOTLIGHT_PADDING,
    left: SPOTLIGHT_PADDING,
  }
  for (const element of avoid) {
    // Measured the way the anchor is, so a neighbour scrolled out of its own
    // panel cannot shorten a halo from under it. Nothing visible, nothing to
    // make room for.
    const visible = visibleAnchorRect(element)
    if (!visible.width || !visible.height) continue
    const box = {
      left: visible.left,
      top: visible.top,
      right: visible.left + visible.width,
      bottom: visible.top + visible.height,
    }
    const alongX = spans(rect.left, rectRight, box.left, box.right)
    const alongY = spans(rect.top, rectBottom, box.top, box.bottom)
    if (alongX && spans(rect.top - SPOTLIGHT_PADDING, rect.top, box.top, box.bottom)) {
      halo.top = Math.min(halo.top, Math.max(0, rect.top - box.bottom))
    }
    if (alongX && spans(rectBottom, rectBottom + SPOTLIGHT_PADDING, box.top, box.bottom)) {
      halo.bottom = Math.min(halo.bottom, Math.max(0, box.top - rectBottom))
    }
    if (alongY && spans(rect.left - SPOTLIGHT_PADDING, rect.left, box.left, box.right)) {
      halo.left = Math.min(halo.left, Math.max(0, rect.left - box.right))
    }
    if (alongY && spans(rectRight, rectRight + SPOTLIGHT_PADDING, box.left, box.right)) {
      halo.right = Math.min(halo.right, Math.max(0, box.left - rectRight))
    }
  }
  return halo
}

// The corners of the floating card the anchor fills, or null when the anchor
// is not a whole card (a rail row, the composer inside the conversation card).
// The panel library puts the card's classes on a div inside the marked one, so
// the corners come from the first rounded element from the anchor up to it.
function cardCorners(element: HTMLElement): CardCorners | null {
  const card = element.closest<HTMLElement>(CARD_SELECTOR)
  if (!card) return null
  const own = element.getBoundingClientRect()
  const box = card.getBoundingClientRect()
  const edges = ["left", "top", "right", "bottom"] as const
  if (edges.some((edge) => Math.abs(own[edge] - box[edge]) > 1)) return null
  for (let node: HTMLElement | null = element; node && card.contains(node); node = node.parentElement) {
    const style = getComputedStyle(node)
    if (!(parseFloat(style.borderTopLeftRadius) > 0)) continue
    return {
      borderTopLeftRadius: style.borderTopLeftRadius,
      borderTopRightRadius: style.borderTopRightRadius,
      borderBottomRightRadius: style.borderBottomRightRadius,
      borderBottomLeftRadius: style.borderBottomLeftRadius,
      // Empty where the browser has no corner-shape; the candidate register
      // squircles its cards where it does.
      cornerShape: style.getPropertyValue("corner-shape"),
    }
  }
  return null
}

// 2 px off the control, as the mock-up's outline.
function readRingBox(element: HTMLElement, ring?: string): AnchorBox | null {
  const rect = ring && element.querySelector(ring)?.getBoundingClientRect()
  return rect ? { left: rect.left - 2, top: rect.top - 2, width: rect.width + 4, height: rect.height + 4 } : null
}

// Serialized so useSyncExternalStore can compare snapshots by value. A
// floating card is lit on its own box and corners with no halo: it already
// stands clear of its neighbours, and a halo would run past its 8 px inset to
// the window edge.
export function readSpotlight(element: HTMLElement | null, avoid: readonly HTMLElement[], ring?: string): string {
  if (!element) return ""
  const rect = visibleAnchorRect(element)
  const corners = cardCorners(element)
  const halo = corners ? NO_HALO : haloPadding(rect, avoid)
  // Clamped to the viewport last: an anchor flush against a window edge pushes
  // its halo off screen, and the ring — drawn inset on this same box — loses
  // the side that fell outside, leaving the cut-out no visible boundary there.
  const left = Math.max(0, rect.left - halo.left)
  const top = Math.max(0, rect.top - halo.top)
  const right = Math.min(window.innerWidth, rect.left + rect.width + halo.right)
  const bottom = Math.min(window.innerHeight, rect.top + rect.height + halo.bottom)
  const spot = { left, top, width: Math.max(0, right - left), height: Math.max(0, bottom - top) }
  return JSON.stringify({ spot, ring: readRingBox(element, ring), corners } satisfies Spotlight)
}

export function parseSpotlight(serialized: string): Spotlight {
  return serialized ? (JSON.parse(serialized) as Spotlight) : { spot: NO_BOX, ring: null, corners: null }
}
