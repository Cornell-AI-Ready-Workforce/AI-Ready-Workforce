// The conversion of the browser's tree to the lxml tree output_html_v1 checks,
// with the places the browser built differently put back as libxml2 has them.

import { decodeTexts, refuse } from "@/lib/aiw/html-contract/characters"
import type { DocumentFrame } from "@/lib/aiw/html-contract/libxml-writer"
import { IMPLIED_TAGS, type SourceTags } from "@/lib/aiw/html-contract/source-scan"

import { BROWSER_KEEPS } from "./source-policy"
import { append, createElement, type OutputElement, type OutputNode } from "./tree"

const HTML_NAMESPACE = "http://www.w3.org/1999/xhtml"
const asciiLower = (name: string) => name.replace(/[A-Z]+/g, (letters) => letters.toLowerCase())

export type TableText = { source: string; texts: string[] }

// U+FDD0, a noncharacter: checkControls refuses it in every source, so no
// comment the source writes holds it.
export const TABLE_TEXT_MARKER = "\ufdd0"

/**
 * The source with each run of text written directly in a table replaced by a
 * comment holding only TABLE_TEXT_MARKER, which the browser keeps where libxml2
 * keeps the text; texts holds the runs, decoded.
 */
export function holdTableText(source: string, runs: ReadonlyArray<readonly [number, number]>): TableText {
  if (runs.length === 0) return { source, texts: [] }
  const marker = TABLE_TEXT_MARKER
  let held = ""
  let copied = 0
  const texts = runs.map(([start, end]) => {
    held += `${source.slice(copied, start)}<!--${marker}-->`
    copied = end
    return source.slice(start, end)
  })
  const encoded = texts.flatMap((text, index) => (text.includes("&") ? [index] : []))
  decodeTexts(encoded.map((index) => texts[index])).forEach((text, position) => {
    texts[encoded[position]] = text
  })
  return { source: held + source.slice(copied), texts }
}

// lenient: keep the content of elements the browser added, and of the element
// written at start index splice; indexes: each paired element's start tag;
// held: the table text to put back at its markers, the next one first.
type Pairing = {
  index: number; lenient: boolean; splice?: number; spliced?: boolean; indexes: Map<OutputElement, number>; held?: TableText; heldNext: number
}

// The element is the start tag written at index: its name and attribute names.
// The scan lowercases every letter; the parsers lowercase only ASCII ones.
// The names compare in any order: Firefox 115 puts attributes that map to
// style, such as lang, after the others.
function writtenAt(element: Element, tags: SourceTags, index: number | undefined): boolean {
  const written = index === undefined ? undefined : tags.starts[index]
  return written !== undefined && written.name === element.localName.toLowerCase() &&
    [...written.names].sort().join() === Array.from(element.attributes, (attribute) => attribute.name.toLowerCase()).sort().join()
}

function pairs(element: Element, tags: SourceTags, next: Pairing): boolean {
  // The spliced element, met earlier where the browser moved it, keeps no place in the sequence.
  if (next.index === next.splice && next.spliced) next.index += 1
  return writtenAt(element, tags, next.index)
}

/**
 * The lxml tree of a parsed element: each element paired, in document order,
 * with the start tag that wrote it. The browser may add only html, head, body
 * and a tbody around a table's rows; the tree leaves out the tbody, and a
 * lenient tree also leaves out every other element the browser added, such
 * as a reopened link, keeping their content in place.
 */
function convertElement(element: Element, tags: SourceTags, next: Pairing): OutputElement {
  const attributes = Array.from(element.attributes, (attribute): [string, string] => [asciiLower(attribute.name), attribute.value])
  const paired = pairs(element, tags, next)
  if (paired) {
    // The canonical file keeps the written order.
    const { names } = tags.starts[next.index]
    attributes.sort(([a], [b]) => names.indexOf(a.toLowerCase()) - names.indexOf(b.toLowerCase()))
  }
  const converted = createElement(asciiLower(element.localName), attributes)
  if (paired) {
    converted.bare = tags.starts[next.index].bare
    next.indexes.set(converted, next.index)
    next.index += 1
  }
  // ownText: false for the moved element, whose own text and comments stay its own, out of the parent's checks.
  const addChildren = (parent: OutputElement, source: Element, ownText = true) => {
    // A template's content lives in its own fragment; libxml2 keeps it in place.
    const nodes = source.localName === "template" && "content" in source ? (source as HTMLTemplateElement).content.childNodes : source.childNodes
    for (const node of Array.from(nodes)) {
      if (node.nodeType === Node.TEXT_NODE || node.nodeType === Node.COMMENT_NODE) {
        // A held marker stands for table text; it is read even when skipped, so the next marker gets the next text.
        const held = node.nodeType === Node.COMMENT_NODE && next.held !== undefined && (node as Comment).data === TABLE_TEXT_MARKER
        const data = held ? next.held!.texts[next.heldNext++] : (node as CharacterData).data
        if (ownText) append(parent, { type: held || node.nodeType === Node.TEXT_NODE ? "text" : "comment", data, parent: null })
        continue
      }
      if (node.nodeType !== Node.ELEMENT_NODE) continue
      const child = node as Element
      const name = asciiLower(child.localName)
      const paired = pairs(child, tags, next)
      // The moved element, in sequence or earlier where the browser put it: keep its content there.
      if (paired ? next.index === next.splice : !next.spliced && writtenAt(child, tags, next.splice)) {
        next.spliced = true
        if (paired) next.index += 1
        addChildren(parent, child, false)
      } else if (paired || IMPLIED_TAGS.has(name)) append(parent, convertElement(child, tags, next))
      else if ((name === "tbody" && child.namespaceURI === HTML_NAMESPACE) || next.lenient) addChildren(parent, child)
      else refuse("source_repaired")
    }
  }
  addChildren(converted, element)
  return converted
}

export type ConvertedTree = { root: OutputElement; indexes: Map<OutputElement, number> }

/** A parsed fragment's lxml tree: the element and its content. */
export function convertFragment(element: Element, tags: SourceTags): OutputElement {
  const next: Pairing = { index: 0, lenient: false, indexes: new Map(), heldNext: 0 }
  const converted = convertElement(element, tags, next)
  if (next.index !== tags.starts.length) refuse("source_repaired")
  return converted
}

// libxml2 closed the heading or list before the element at each start index;
// the browser nested the element and the content after it in that element.
// The content moves out after the closed element; each sibling list is
// rebuilt once, so wide trees stay linear.
function repair(indexes: Map<OutputElement, number>, repairs: readonly number[]): void {
  if (repairs.length === 0) return
  const elements = new Map(Array.from(indexes, ([element, index]) => [index, element]))
  const after = new Map<OutputNode, OutputNode[]>()
  const parents = new Set<OutputElement>()
  for (const index of repairs) {
    const element = elements.get(index)
    const closed = element?.parent
    if (!element || !closed?.parent || !BROWSER_KEEPS.has(closed.tag)) continue
    after.set(closed, closed.children.splice(closed.children.indexOf(element)))
    parents.add(closed.parent)
  }
  for (const parent of parents) {
    const children: OutputNode[] = []
    const place = (node: OutputNode) => {
      node.parent = parent
      children.push(node)
      for (const moved of after.get(node) ?? []) place(moved)
    }
    for (const child of parent.children) place(child)
    parent.children = children
  }
}

/**
 * The document's lxml tree; frame holds what libxml2 keeps around head and
 * body, and held the text written directly in tables. A lenient tree holds
 * the content of elements the browser added, and of the element at start
 * index splice instead of the element; indexes maps each paired element to its start tag.
 */
export function convertDocument(
  parsed: Document, tags: SourceTags, frame: DocumentFrame,
  { repairs, held, lenient = false, splice }: { repairs: readonly number[]; held: TableText; lenient?: boolean; splice?: number },
): ConvertedTree {
  const next: Pairing = { index: 0, lenient, splice, indexes: new Map(), held, heldNext: 0 }
  const root = convertElement(parsed.documentElement, tags, next)
  if (next.index !== tags.starts.length && !lenient) refuse("source_repaired")
  repair(next.indexes, repairs)
  const head = root.children.findIndex((child) => child.type === "element" && child.tag === "head")
  const body = root.children.findIndex((child) => child.type === "element" && child.tag === "body")
  const kept = root.children.slice(head, body + 1)
  root.children = []
  for (const item of frame.afterHtmlTag) append(root, { ...item, parent: null })
  for (const node of kept) append(root, node)
  for (const item of frame.afterBody) append(root, { ...item, parent: null })
  // The browser appended what it moved from after </body> and </html> at the
  // end of the body; take it off again, last first.
  for (const item of [...frame.moved].reverse()) {
    let last = kept.at(-1)!
    while (last.type === "element" && last.children.length > 0) last = last.children.at(-1)!
    if (last.type !== item.type || last.parent === null) refuse("source_repaired")
    if (last.type === "text" && last.data.length > item.data.length) {
      last.data = last.data.slice(0, last.data.length - item.data.length)
    } else {
      last.parent.children.pop()
    }
  }
  return { root, indexes: next.indexes }
}
