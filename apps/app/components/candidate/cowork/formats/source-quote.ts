import type { PreparedContextSelection } from "@/components/candidate/cowork/context-selection"
import { TOOLBAR_SIZE, toolbarPosition, type SelectionLine } from "@/components/candidate/cowork/selection-toolbar"
import type { SourceFrameSelection } from "@/components/candidate/cowork/source-frame"
import type { Box } from "@/components/candidate/cowork/source-frame-bridge"

// Python's str.isspace set, which the server's re \s matches
// (apps/api/app/core/source_html.py normalize_quote). It is not JavaScript's
// \s: U+001C–U+001F and U+0085 are whitespace there, and U+FEFF is not.
const SPACE = "\\t\\n\\v\\f\\r\\u001c-\\u0020\\u0085\\u00a0\\u1680\\u2000-\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000"
const SPACE_RUN = new RegExp(`[${SPACE}]+`, "gu")
const EDGE_SPACE = new RegExp(`^[${SPACE}]+|[${SPACE}]+$`, "gu")

/**
 * The quote as the server normalizes it before it checks the hash
 * (architecture/source-html-v1.md § Source context items): NFC, then each
 * whitespace run to one space, then trimmed.
 */
export function normalizeQuote(quote: string): string {
  return quote.normalize("NFC").replace(SPACE_RUN, " ").replace(EDGE_SPACE, "")
}

function line(box: Box): SelectionLine {
  return { left: box.left, top: box.top, width: box.right - box.left, bottom: box.bottom }
}

/**
 * The Add to chat toolbar's place for a frame selection: centred above the
 * first line when it fits inside the frame, else below the last line, always
 * inside the frame's visible bounds (architecture/source-html-v1.md § Bridge).
 * Null when the visible frame cannot hold the toolbar.
 */
export function sourceSelectionPosition(selection: SourceFrameSelection): PreparedContextSelection["position"] | null {
  const { frame } = selection
  if (frame.right - frame.left < TOOLBAR_SIZE.width || frame.bottom - frame.top < TOOLBAR_SIZE.height) return null
  const lines = [selection.firstLine, selection.lastLine].flatMap((box) => (box ? [line(box)] : []))
  return toolbarPosition(lines.length > 0 ? lines : [line(selection.rect)], TOOLBAR_SIZE, {
    left: frame.left,
    right: frame.right,
    top: frame.top,
    bottom: frame.bottom,
  })
}
