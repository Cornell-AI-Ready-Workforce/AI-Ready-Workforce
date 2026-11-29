// The deck's selection bridge: plain DOM, no React. It reads a selection in the
// deck's shadow root as one element id plus UTF-16 offsets into that element's
// flattened text (the context-item contract), and moves the rendered deck to a
// slide or an element.

const ELEMENT_NODE = 1
const TEXT_NODE = 3

// The deck contract's text elements; only these carry a selectable data-id.
export const DECK_TEXT_ELEMENTS = [
  "h1", "h2", "h3", "p", "li", "td", "th", "figcaption", "aside[data-notes]",
].map((tag) => `${tag}[data-id]`).join(",")

export type DeckSelection = {
  elementId: string
  // Null for an element outside any slide (an output document or email).
  slide: number | null
  startUtf16: number
  endUtf16: number
  quote: string
}

type BoundaryPoint = { node: Node; offset: number }

function isBreak(node: Node): boolean {
  return node.nodeType === ELEMENT_NODE && (node as Element).localName === "br"
}

function flatLength(node: Node): number {
  if (node.nodeType === TEXT_NODE) return (node as Text).data.length
  if (isBreak(node)) return 1
  let length = 0
  for (const child of node.childNodes) length += flatLength(child)
  return length
}

/**
 * The flattening rule the API parser shares: the element's descendant text
 * nodes in document order, each br as "\n", no whitespace collapsing, no
 * trimming. Entities arrive decoded from the HTML parser.
 */
export function flattenDeckText(element: Element): string {
  let text = ""
  const visit = (node: Node) => {
    if (node.nodeType === TEXT_NODE) text += (node as Text).data
    else if (isBreak(node)) text += "\n"
    else for (const child of node.childNodes) visit(child)
  }
  visit(element)
  return text
}

// The flattened offset of a boundary point inside element.
function flatOffset(element: Element, point: BoundaryPoint): number {
  let total = 0
  const visit = (node: Node): boolean => {
    if (node === point.node) {
      if (node.nodeType === TEXT_NODE) total += point.offset
      else if (node.nodeType === ELEMENT_NODE) {
        for (let index = 0; index < point.offset; index += 1) total += flatLength(node.childNodes[index])
      }
      return true
    }
    if (node.nodeType === TEXT_NODE) total += (node as Text).data.length
    else if (isBreak(node)) total += 1
    else for (const child of node.childNodes) if (visit(child)) return true
    return false
  }
  visit(element)
  return total
}

function textElementOf(node: Node, textElements: string): Element | null {
  const element = node.nodeType === ELEMENT_NODE ? (node as Element) : node.parentElement
  return element?.closest(textElements) ?? null
}

function liveRange(root: ShadowRoot, start: BoundaryPoint, end: BoundaryPoint): Range {
  const range = root.ownerDocument.createRange()
  range.setStart(start.node, start.offset)
  range.setEnd(end.node, end.offset)
  return range
}

// A StaticRange is not updated when the DOM changes, so an edit can leave its
// offsets past the end of a node.
function inBounds(container: Node, offset: number): boolean {
  return offset <= (container.nodeType === TEXT_NODE ? (container as Text).data.length : container.childNodes.length)
}

function validRange(range: AbstractRange): boolean {
  return inBounds(range.startContainer, range.startOffset) && inBounds(range.endContainer, range.endOffset)
}

/**
 * The selection's range inside the deck's shadow root. getComposedRanges is
 * the standard read across a shadow boundary; without it the selection's own
 * range is used, which holds shadow nodes only where a browser exposes them.
 */
export function deckRange(root: ShadowRoot, selection: Selection | null): AbstractRange | null {
  if (!selection || selection.rangeCount === 0) return null
  const range = typeof selection.getComposedRanges === "function"
    ? selection.getComposedRanges({ shadowRoots: [root] })[0]
    : selection.getRangeAt(0)
  if (!range || range.collapsed) return null
  return root.contains(range.startContainer) && root.contains(range.endContainer) ? range : null
}

/** The selection inside the deck as a live Range, caret included; for editing. */
export function deckCaret(root: ShadowRoot, selection: Selection | null): Range | null {
  if (!selection || selection.rangeCount === 0) return null
  const range = typeof selection.getComposedRanges === "function"
    ? selection.getComposedRanges({ shadowRoots: [root] })[0]
    : selection.getRangeAt(0)
  if (!range || !validRange(range) || !root.contains(range.startContainer) || !root.contains(range.endContainer)) return null
  return range instanceof Range
    ? range
    : liveRange(root, { node: range.startContainer, offset: range.startOffset }, { node: range.endContainer, offset: range.endOffset })
}

// The screen box of each line of a deck range; a StaticRange has no geometry of its own.
export function deckRangeLines(root: ShadowRoot, range: AbstractRange): DOMRect[] {
  const live = range instanceof Range
    ? range
    : liveRange(root, { node: range.startContainer, offset: range.startOffset }, { node: range.endContainer, offset: range.endOffset })
  return Array.from(live.getClientRects()).filter((rect) => rect.width > 0)
}

/**
 * One text element and its offsets, or null for a selection across two
 * elements or outside a text element. A selection that runs only over
 * whitespace into the next element (a triple-click) keeps to the element it
 * selects. textElements names the format's text elements.
 */
export function resolveDeckRange(
  root: ShadowRoot,
  range: AbstractRange,
  textElements: string = DECK_TEXT_ELEMENTS,
): DeckSelection | null {
  if (!validRange(range)) return null
  let start: BoundaryPoint = { node: range.startContainer, offset: range.startOffset }
  let end: BoundaryPoint = { node: range.endContainer, offset: range.endOffset }
  const startElement = textElementOf(start.node, textElements)
  const endElement = textElementOf(end.node, textElements)
  let element: Element | null = null
  if (startElement && startElement === endElement) {
    element = startElement
  } else if (startElement && !liveRange(root, { node: startElement, offset: startElement.childNodes.length }, end).toString().trim()) {
    element = startElement
    end = { node: startElement, offset: startElement.childNodes.length }
  } else if (endElement && !liveRange(root, start, { node: endElement, offset: 0 }).toString().trim()) {
    element = endElement
    start = { node: endElement, offset: 0 }
  }
  const elementId = element?.getAttribute("data-id")
  const slideElement = element?.closest("section[data-slide]")
  const slide = slideElement ? Number(slideElement.getAttribute("data-slide")) : null
  if (!element || !elementId || (slide !== null && !Number.isInteger(slide))) return null
  const startUtf16 = flatOffset(element, start)
  const endUtf16 = flatOffset(element, end)
  const quote = flattenDeckText(element).slice(startUtf16, endUtf16)
  if (!quote.trim()) return null
  return { elementId, slide, startUtf16, endUtf16, quote }
}

export function readDeckSelection(root: ShadowRoot, selection: Selection | null): DeckSelection | null {
  const range = deckRange(root, selection)
  return range ? resolveDeckRange(root, range) : null
}

// Shows one slide; the deck frame hides every slide without the marker.
export function gotoDeckSlide(root: ShadowRoot, slide: number): void {
  for (const section of root.querySelectorAll("main[data-deck] > section[data-slide]")) {
    section.toggleAttribute("data-deck-current", section.getAttribute("data-slide") === String(slide))
  }
}

// Marks one element (null clears the mark) and answers the slide that holds it.
export function highlightDeckElement(root: ShadowRoot, elementId: string | null): number | null {
  let slide: number | null = null
  for (const element of root.querySelectorAll("[data-id]")) {
    const match = elementId !== null && element.getAttribute("data-id") === elementId
    element.toggleAttribute("data-deck-highlight", match)
    if (match) slide = Number(element.closest("section[data-slide]")?.getAttribute("data-slide")) || null
  }
  return slide
}
