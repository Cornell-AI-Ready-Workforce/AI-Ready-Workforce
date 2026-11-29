// The Add to chat toolbar's place over a selection, shared by every selection
// toolbar and the deck's selection bubble (L195).

// The toolbar is a 26 px button in 4 px padding and a 1 px border. It is centred
// with a transform, so its width is never measured: half the widest label's
// width keeps it on screen.
const TOOLBAR_HEIGHT = 36
const TOOLBAR_HALF_WIDTH = 64
const TOOLBAR_GAP = 8
const VIEWPORT_MARGIN = 8
// The workspace top bar (top-bar.tsx, h-12) spans the viewport top. The toolbar
// never covers it.
const TOP_BAR_HEIGHT = 48

/** The Add to chat toolbar's box: the 26 px button in its padding and border, at its widest label. */
export const TOOLBAR_SIZE = { width: 2 * TOOLBAR_HALF_WIDTH, height: TOOLBAR_HEIGHT } as const

export type SelectionLine = Pick<DOMRect, "left" | "top" | "width" | "bottom">

type ToolbarBounds = { left: number; right: number; top: number; bottom: number }

// L185, L192: centred above the first line of the selection when it fits between
// the top of the bounds and that line, or else below its last line, kept inside
// the bounds. The default bounds are the window under the top bar. L195: the
// deck's selection bubble takes the same rule, with its own size and its
// visible pane as the bounds.
export function toolbarPosition(
  lines: SelectionLine[],
  size: { width: number; height: number } = TOOLBAR_SIZE,
  bounds: ToolbarBounds = {
    left: VIEWPORT_MARGIN,
    right: window.innerWidth - VIEWPORT_MARGIN,
    top: TOP_BAR_HEIGHT + VIEWPORT_MARGIN,
    bottom: window.innerHeight - VIEWPORT_MARGIN,
  },
): { left: number; top: number; centered: true } {
  const first = lines[0]
  const last = lines.at(-1)
  const centre = (line: SelectionLine | undefined) => Math.max(
    bounds.left + size.width / 2,
    Math.min(bounds.right - size.width / 2, line ? line.left + line.width / 2 : 0),
  )
  const above = (first?.top ?? 0) - TOOLBAR_GAP - size.height
  if (above >= bounds.top) return { left: centre(first), top: above, centered: true }
  return {
    left: centre(last),
    top: Math.max(bounds.top, Math.min(bounds.bottom - size.height, (last?.bottom ?? 0) + TOOLBAR_GAP)),
    centered: true,
  }
}

export type BubbleSize = { width: number; height: number }

export type Box = { left: number; right: number; top: number; bottom: number }

// A bubble's box when it cannot be measured (no layout): ContextSelectionAction
// keeps 128 px for its button, which is the 26 px small Button.
export const ASSUMED_BUBBLE_SIZE: BubbleSize = { width: 128, height: 26 }

/**
 * A selection bubble's place inside the visible pane (the deck's and an
 * output's), by the rule of every other selection (L185, L195): centred above
 * the first line, or below the last line when it does not fit above. Null when
 * the selection is scrolled out of the visible pane, or when the visible pane
 * cannot hold the bubble at all.
 */
export function placeBubble(lines: SelectionLine[], visible: Box, size: BubbleSize): { left: number; top: number } | null {
  if (lines.length === 0) return null
  if (visible.right - visible.left < size.width || visible.bottom - visible.top < size.height) return null
  if (Math.max(...lines.map((line) => line.bottom)) <= visible.top || Math.min(...lines.map((line) => line.top)) >= visible.bottom) return null
  if (Math.max(...lines.map((line) => line.left + line.width)) <= visible.left || Math.min(...lines.map((line) => line.left)) >= visible.right) return null
  const place = toolbarPosition(lines, size, visible)
  return { left: place.left - size.width / 2, top: place.top }
}

// The part of the pane on screen: the tab panel that scrolls the preview, an
// inner scroll box that holds it (History's Before and After), and the window.
export function visiblePane(preview: Element, view: Window): Box {
  const boxes = [preview.closest("[data-deck-scroll]"), preview.closest('[role="tabpanel"]') ?? preview]
    .flatMap((element) => (element ? [element.getBoundingClientRect()] : []))
  return boxes.reduce<Box>(
    (visible, box) => ({
      left: Math.max(visible.left, box.left),
      right: Math.min(visible.right, box.right),
      top: Math.max(visible.top, box.top),
      bottom: Math.min(visible.bottom, box.bottom),
    }),
    { left: 0, right: view.innerWidth, top: 0, bottom: view.innerHeight },
  )
}

export function plainLine(rect: DOMRect): SelectionLine {
  return { left: rect.left, top: rect.top, width: rect.width, bottom: rect.bottom }
}
