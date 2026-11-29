// The parsed output file as lxml holds it: lowercase element and attribute
// names (SVG included), attributes in source order, the attributes written
// without a value, no tbody the source never wrote, and the whitespace that
// libxml2 keeps where the browser drops or moves it. The checks, the text
// projection, the operations and the canonical writer all read this tree.

import { strip } from "@/lib/aiw/html-contract/characters"
import { attributeHtml, escapeText } from "@/lib/aiw/html-contract/libxml-writer"
import { HTML_VOID_TAGS } from "@/lib/aiw/html-contract/source-scan"

export type OutputElement = {
  type: "element"
  tag: string
  attributes: Map<string, string>
  bare: Set<string>
  children: OutputNode[]
  parent: OutputElement | null
}
export type OutputText = { type: "text"; data: string; parent: OutputElement | null }
export type OutputComment = { type: "comment"; data: string; parent: OutputElement | null }
export type OutputNode = OutputElement | OutputText | OutputComment

export function createElement(tag: string, attributes: Iterable<readonly [string, string]> = []): OutputElement {
  return { type: "element", tag, attributes: new Map(attributes), bare: new Set(), children: [], parent: null }
}

export function append(parent: OutputElement, node: OutputNode): void {
  node.parent = parent
  parent.children.push(node)
}

/** The element children, without text and comments (deck_html_rules.py's _children). */
export function elementChildren(element: OutputElement): OutputElement[] {
  return element.children.filter((child): child is OutputElement => child.type === "element")
}

/** The element and its descendant elements in document order (lxml's iter()). */
export function* descendants(element: OutputElement): Generator<OutputElement> {
  yield element
  for (const child of element.children) if (child.type === "element") yield* descendants(child)
}

export function* ancestors(node: OutputNode): Generator<OutputElement> {
  for (let parent = node.parent; parent !== null; parent = parent.parent) yield parent
}

export function inSvg(node: OutputNode): boolean {
  for (const parent of ancestors(node)) if (parent.tag === "svg") return true
  return false
}

/** Direct text other than whitespace: lxml's text and child tails. */
export function holdsText(element: OutputElement): boolean {
  return element.children.some((child) => child.type === "text" && strip(child.data) !== "")
}

/** deck_html.py's flatten_text: descendant text in document order, each br a line feed. */
export function flattenText(node: OutputNode): string {
  const parts: string[] = []
  const visit = (current: OutputNode) => {
    if (current.type === "text") parts.push(current.data)
    else if (current.type === "element" && current.tag === "br") parts.push("\n")
    else if (current.type === "element") current.children.forEach(visit)
  }
  visit(node)
  return parts.join("")
}

// libxml2 writes a raw-text element's text as it is.
const RAW_TEXT = new Set(["style", "script"])

// Appends the node as libxml2 writes it; one list keeps deep trees linear.
function writeNode(node: OutputNode, parts: string[]): void {
  if (node.type === "text") {
    parts.push(node.parent !== null && RAW_TEXT.has(node.parent.tag) ? node.data : escapeText(node.data))
    return
  }
  if (node.type === "comment") {
    parts.push(`<!--${node.data}-->`)
    return
  }
  parts.push(`<${node.tag}`)
  for (const [name, value] of node.attributes) parts.push(attributeHtml(name, value, node.bare.has(name)))
  parts.push(">")
  if (HTML_VOID_TAGS.has(node.tag)) return
  for (const child of node.children) writeNode(child, parts)
  // deck_html_rules.py's _serialize keeps the end tag of every element.
  parts.push(`</${node.tag}>`)
}

/** An element of the tree as the server's lxml writer prints it. */
export function writeElement(element: OutputElement): string {
  const parts: string[] = []
  writeNode(element, parts)
  return parts.join("")
}

/** The whole file as the server stores it: canonical UTF-8 serialization. */
export function writeOutput(root: OutputElement): string {
  return `<!DOCTYPE html>\n${writeElement(root)}`
}

export function utf8Length(text: string): number {
  return new TextEncoder().encode(text).length
}
