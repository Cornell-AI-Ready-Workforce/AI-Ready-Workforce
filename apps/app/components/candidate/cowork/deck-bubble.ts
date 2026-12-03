import { type DeckDraft, draftElement, FONT_FIELDS, type FontField, rangeHasMark } from "./deck-editor"
import { readFontStyle } from "./deck-sanitize"
import { deckCaret, deckRange, deckRangeLines, resolveDeckRange, type DeckSelection } from "./deck-selection"
import { type Box, plainLine, type SelectionLine, visiblePane } from "./selection-toolbar"

// The deck selection bubble's snapshot, read from the canvas DOM and the draft.
export type DeckBubble = DeckSelection & {
  lines: SelectionLine[]
  visible: Box
  marks: { strong: boolean; em: boolean; a: boolean }
  fonts: Partial<Record<FontField, string>>
}

// A slide whose text overflows scrolls (the template's overflow:auto), so a
// line scrolled out of the slide's box is not on screen.
function onSlide(line: DOMRect, slideBox: DOMRect): boolean {
  return line.bottom > slideBox.top && line.top < slideBox.bottom && line.right > slideBox.left && line.left < slideBox.right
}

// The element's Family, Size and Weight tokens, as the bubble's font lists show them.
function elementFonts(element: Element | null): DeckBubble["fonts"] {
  const fonts = element ? readFontStyle(element) : new Map<string, string>()
  return Object.fromEntries(
    (Object.entries(FONT_FIELDS) as Array<[FontField, string]>).flatMap(([field, property]) => {
      const token = fonts.get(property)
      return token ? [[field, token]] : []
    }),
  )
}

// Serialized so useSyncExternalStore compares snapshots by value. Everything
// the bubble shows is read from the DOM here, on every render and event.
export function readDeckBubble(root: ShadowRoot | null, slide: number, draft: DeckDraft | null): string {
  if (!root || !draft) return ""
  const selection = root.ownerDocument.getSelection()
  const range = deckRange(root, selection)
  const resolved = range ? resolveDeckRange(root, range) : null
  const preview = root.host.closest("[data-deck-preview]")
  const view = root.ownerDocument.defaultView
  const slideBox = root.querySelector("section[data-deck-current]")?.getBoundingClientRect()
  if (!range || !resolved || resolved.slide !== slide || !preview || !view || !slideBox) return ""
  const element = draftElement(draft, resolved.elementId)
  const caret = deckCaret(root, selection)
  const bubble: DeckBubble = {
    ...resolved,
    lines: deckRangeLines(root, range).filter((line) => onSlide(line, slideBox)).map(plainLine),
    visible: visiblePane(preview, view),
    marks: {
      strong: Boolean(caret && element && rangeHasMark(caret, "strong", element)),
      em: Boolean(caret && element && rangeHasMark(caret, "em", element)),
      a: Boolean(caret && element && rangeHasMark(caret, "a", element)),
    },
    fonts: elementFonts(element),
  }
  return JSON.stringify(bubble)
}

// A pinned snapshot predates the font choices made from its bubble, so its
// fonts are read again. Edits change the draft in place, so this runs in the
// store snapshot, which React reads on every render: a value derived in render
// stays cached by the React Compiler on the same draft object.
export function refreshFonts(snapshot: string, draft: DeckDraft): string {
  if (!snapshot) return ""
  const bubble = JSON.parse(snapshot) as DeckBubble
  return JSON.stringify({ ...bubble, fonts: elementFonts(draftElement(draft, bubble.elementId)) })
}
