// In-place text editing shared by the deck_html_v1 and output_html_v1 editors:
// plain DOM, no React. A text element holds text and the marks its contract
// allows (its MarkPolicy). The draft is anything with a version that counts
// its changes.

const ELEMENT_NODE = 1
const TEXT_NODE = 3
const HREF_PATTERN = /^(?:https?|mailto):/i

/**
 * The marks a text element may hold and the attributes they keep. href stays
 * on a link whose scheme is allowed. Another listed attribute stays when the
 * policy trusts its value (absent: always).
 */
export type MarkPolicy = {
  tags: ReadonlySet<string>
  attributes: readonly string[]
  trusted?: (mark: Element, name: string, value: string) => boolean
}

/** The deck_html_v1 marks: strong, em, a and br, with class and href. */
export const DECK_MARKS: MarkPolicy = { tags: new Set(["strong", "em", "a", "br"]), attributes: ["href", "class"] }

/**
 * The output_html_v1 marks: also span, and style and class on every mark. The
 * file's own style and class values were validated with it, so a mark keeps
 * those; anything a browser adds (a styled span, a pasted class) goes.
 */
export function outputMarks(saved: Element): MarkPolicy {
  const values = new Set<string>()
  for (const mark of saved.querySelectorAll("strong,em,a,br,span")) {
    for (const name of ["style", "class"]) {
      const value = mark.getAttribute(name)
      if (value !== null) values.add(`${mark.localName}|${name}|${value}`)
    }
  }
  return {
    tags: new Set(["strong", "em", "a", "br", "span"]),
    attributes: ["href", "style", "class"],
    trusted: (mark, name, value) => values.has(`${mark.localName}|${name}|${value}`),
  }
}

export type VersionedDraft = { version: number }

function escapeText(text: string): string {
  return text.replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;")
}

function escapeAttribute(value: string): string {
  return value.replaceAll("&", "&amp;").replaceAll('"', "&quot;")
}

function attribute(name: string, value: string | null): string {
  return value === null ? "" : ` ${name}="${escapeAttribute(value)}"`
}

/** A text element's inner HTML: text and marks with the policy's attributes, href first. */
export function inlineHtml(element: Element, policy: MarkPolicy = DECK_MARKS): string {
  let html = ""
  for (const node of element.childNodes) {
    if (node.nodeType === TEXT_NODE) {
      html += escapeText((node as Text).data)
    } else if (node.nodeType === ELEMENT_NODE) {
      const mark = node as Element
      const tag = mark.localName
      const attributes = policy.attributes
        .map((name) => (name === "href" ? (tag === "a" ? attribute("href", mark.getAttribute("href") ?? "") : "") : attribute(name, mark.getAttribute(name))))
        .join("")
      html += tag === "br" ? `<br${attributes}>` : `<${tag}${attributes}>${inlineHtml(mark, policy)}</${tag}>`
    }
  }
  return html
}

export function unwrap(element: Element): void {
  element.replaceWith(...Array.from(element.childNodes))
}

/**
 * Keeps an edited element inside its contract after the browser has typed in
 * it: any element outside the marks (a b, a font) gives way to its text, marks
 * keep only the attributes the policy allows, a span left with none goes, and
 * the lone br a browser leaves in an emptied element goes.
 */
export function normalizeEditable(element: Element, policy: MarkPolicy = DECK_MARKS): void {
  for (const child of Array.from(element.querySelectorAll("*"))) {
    if (!element.contains(child)) continue
    if (!policy.tags.has(child.localName)) {
      unwrap(child)
      continue
    }
    for (const name of child.getAttributeNames()) {
      const kept = name === "href"
        ? child.localName === "a"
        : policy.attributes.includes(name) && (policy.trusted?.(child, name, child.getAttribute(name) ?? "") ?? true)
      if (!kept) child.removeAttribute(name)
    }
    if (child.localName === "a" && !HREF_PATTERN.test(child.getAttribute("href") ?? "")) unwrap(child)
    else if (child.localName === "span" && child.attributes.length === 0) unwrap(child)
  }
  for (const comment of Array.from(element.childNodes).filter((node) => node.nodeType === 8)) comment.remove()
  if (element.childNodes.length === 1 && element.firstChild instanceof Element && element.firstChild.localName === "br") {
    element.firstChild.remove()
  }
}

/**
 * Paste and drop: text only, line breaks as br. Answers the caret after the
 * inserted text; a live range given in moves there too.
 */
export function insertPlainText(
  draft: VersionedDraft,
  element: Element,
  range: Range | null,
  text: string,
  marks: MarkPolicy = DECK_MARKS,
): Range {
  const ownerDocument = element.ownerDocument
  const fragment = ownerDocument.createDocumentFragment()
  text.replace(/\r\n?/g, "\n").split("\n").forEach((line, index) => {
    if (index > 0) fragment.append(ownerDocument.createElement("br"))
    if (line) fragment.append(ownerDocument.createTextNode(line))
  })
  const last = fragment.lastChild
  const inside = range && element.contains(range.startContainer) && element.contains(range.endContainer)
  if (inside) {
    range.deleteContents()
    range.insertNode(fragment)
  } else {
    element.append(fragment)
  }
  normalizeEditable(element, marks)
  draft.version += 1
  const caret = ownerDocument.createRange()
  if (last && element.contains(last)) {
    if (last.nodeType === TEXT_NODE) caret.setStart(last, (last as Text).data.length)
    else caret.setStartAfter(last)
  } else {
    caret.setStart(element, element.childNodes.length)
  }
  caret.collapse(true)
  if (inside) {
    range.setStart(caret.startContainer, caret.startOffset)
    range.collapse(true)
  }
  return caret
}

function enclosing(range: Range, tag: string, within: Element): Element | null {
  const start = range.startContainer.nodeType === ELEMENT_NODE ? (range.startContainer as Element) : range.startContainer.parentElement
  const mark = start?.closest(tag) ?? null
  return mark && within.contains(mark) && mark !== within && mark.contains(range.endContainer) ? mark : null
}

/** Whether the range sits inside the mark (for the pressed state of B, I and Link). */
export function rangeHasMark(range: Range, tag: "strong" | "em" | "a", within: Element): boolean {
  return enclosing(range, tag, within) !== null
}

function wrapRange(range: Range, mark: Element, within: Element, marks: MarkPolicy): void {
  mark.append(range.extractContents())
  // A nested mark of the same kind adds nothing.
  for (const inner of Array.from(mark.querySelectorAll(mark.localName))) unwrap(inner)
  range.insertNode(mark)
  normalizeEditable(within, marks)
}

// The part of a mark on one side of the selection, moved into a copy of the
// mark; null when that part holds no text. Marks it leaves empty go.
function markSide(mark: Element, side: Range): Element | null {
  const copy = mark.cloneNode(false) as Element
  copy.append(side.extractContents())
  for (const inner of Array.from(copy.querySelectorAll("strong,em,a"))) {
    if (!inner.textContent && !inner.querySelector("br")) inner.remove()
  }
  return copy.textContent || copy.querySelector("br") ? copy : null
}

// Takes the mark off the selected text only: the text before and after the
// selection stays in copies of the mark.
function unmarkRange(range: Range, mark: Element): void {
  const ownerDocument = mark.ownerDocument
  const after = ownerDocument.createRange()
  after.setStart(range.endContainer, range.endOffset)
  after.setEnd(mark, mark.childNodes.length)
  const before = ownerDocument.createRange()
  before.setStart(mark, 0)
  before.setEnd(range.startContainer, range.startOffset)
  // The end side first: extracting it leaves the start side's offsets as they are.
  const tail = markSide(mark, after)
  const head = markSide(mark, before)
  if (head) mark.before(head)
  if (tail) mark.after(tail)
  unwrap(mark)
}

/** Bold and Italic: wraps the selected text, or takes the mark it sits in off the selected text. */
export function toggleMark(
  draft: VersionedDraft,
  element: Element,
  range: Range,
  tag: "strong" | "em",
  marks: MarkPolicy = DECK_MARKS,
): void {
  if (range.collapsed || !element.contains(range.startContainer) || !element.contains(range.endContainer)) return
  const mark = enclosing(range, tag, element)
  if (mark) unmarkRange(range, mark)
  else wrapRange(range, element.ownerDocument.createElement(tag), element, marks)
  draft.version += 1
}

/** Link: http, https or mailto only. False when the URL is refused. */
export function setLink(
  draft: VersionedDraft,
  element: Element,
  range: Range,
  href: string,
  marks: MarkPolicy = DECK_MARKS,
): boolean {
  const url = href.trim()
  if (!HREF_PATTERN.test(url)) return false
  if (!element.contains(range.startContainer) || !element.contains(range.endContainer)) return false
  const existing = enclosing(range, "a", element)
  if (existing) {
    existing.setAttribute("href", url)
  } else {
    if (range.collapsed) return false
    const link = element.ownerDocument.createElement("a")
    link.setAttribute("href", url)
    wrapRange(range, link, element, marks)
  }
  draft.version += 1
  return true
}

export function removeLink(draft: VersionedDraft, element: Element, range: Range): void {
  const existing = enclosing(range, "a", element)
  if (!existing) return
  unwrap(existing)
  draft.version += 1
}
