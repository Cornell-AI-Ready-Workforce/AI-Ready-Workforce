// output_html_elements.py: per-element checks, run in document order one
// phase at a time: elements (forbidden tags, text nesting, attributes, SVG),
// placement, IDs, then charts and tables.

import { HREF_PATTERN, ID_PATTERN, refuse } from "@/lib/aiw/html-contract/characters"

import { elementKind } from "./css-allowlist"
import { checkStyleAttribute } from "./css-styles"
import {
  ATTRIBUTES, CHART_KINDS, CHART_VALUE, DOCUMENT_TAGS, FLOW_TAGS, FORBIDDEN_TAGS, INLINE_TAGS, MAX_ATTRIBUTE, MAX_CHART_ROWS, MAX_SERIES,
  MAX_TABLE_AREA, PAINT_ATTRIBUTES, SPAN_LIMITS, SPAN_VALUE, STRUCTURAL_TAGS, SVG_ATTRIBUTES, SVG_ID_TAGS, SVG_TAGS, TEXT_TAGS,
} from "./rules"
import { ancestors, descendants, elementChildren, flattenText, holdsText, inSvg, type OutputElement } from "./tree"

export type Context = {
  profile: string
  main: OutputElement
  fragments: ReadonlyMap<string, string>
  seen: Set<string>
  svgSeen: Set<string>
}

const LIST = new Set(["li"])
const TABLE_CHILDREN = new Set(["thead", "tbody", "tr"])
const ROWS = new Set(["tr"])
const CHILD_TAGS: ReadonlyMap<string, ReadonlySet<string>> = new Map([
  ["section", FLOW_TAGS], ["div", FLOW_TAGS], ["header", FLOW_TAGS], ["footer", FLOW_TAGS], ["ul", LIST], ["ol", LIST],
  ["table", TABLE_CHILDREN], ["thead", ROWS], ["tbody", ROWS], ["tr", new Set(["td", "th"])], ["figure", new Set(["figcaption", "table", "svg"])],
])

function htmlTag(tag: string, context: Context): boolean {
  return (DOCUMENT_TAGS.has(tag) || TEXT_TAGS.has(tag) || INLINE_TAGS.has(tag) || STRUCTURAL_TAGS.has(tag) || tag === "svg") &&
    (tag !== "aside" || context.profile === "deck")
}

function textParent(node: OutputElement): OutputElement | null {
  for (const parent of ancestors(node)) if (TEXT_TAGS.has(parent.tag)) return parent
  return null
}

function isSlide(node: OutputElement, context: Context): boolean {
  return context.profile === "deck" && node.tag === "section" && node.parent === context.main
}

function allowedAttributes(node: OutputElement, context: Context): Set<string> {
  const { tag, parent } = node
  const allowed = new Set(["class", "style", ...(ATTRIBUTES.get(tag) ?? [])])
  if (context.profile === "document" && tag === "p") allowed.add("data-meta")
  if (tag === "main") allowed.add(context.profile === "deck" ? "data-deck" : "data-doc")
  if (isSlide(node, context)) for (const name of ["data-slide", "data-id", "data-layout"]) allowed.add(name)
  if (context.profile === "email" && parent === context.main) allowed.add(tag === "header" ? "data-email" : tag === "section" ? "data-body" : "class")
  if (context.profile === "email" && tag === "p" && parent?.tag === "header" && parent.parent === context.main) allowed.add("data-field")
  return allowed
}

// Python's len() counts code points: a surrogate pair is one.
function overCap(value: string): boolean {
  return value.length > MAX_ATTRIBUTE && value.length - (value.match(/[\uD800-\uDBFF][\uDC00-\uDFFF]/g)?.length ?? 0) > MAX_ATTRIBUTE
}

function htmlAttributes(node: OutputElement, context: Context): void {
  const allowed = allowedAttributes(node, context)
  for (const [name, value] of node.attributes) {
    if (name.startsWith("on")) refuse("event_attribute")
    if (name === "src" || name === "srcset") refuse("external_source")
    if (name === "data-id" && !allowed.has(name)) refuse("structural_id")
    if (!allowed.has(name)) refuse("forbidden_attribute")
    const limit = SPAN_LIMITS.get(name)
    if (limit !== undefined && !(SPAN_VALUE.test(value) && Number(value) <= limit)) refuse("forbidden_attribute")
  }
  if (node.tag === "a" && !HREF_PATTERN.test(node.attributes.get("href") ?? "")) refuse("link_href")
  if (node.tag === "meta" && (node.attributes.get("charset") ?? "").toLowerCase() !== "utf-8") refuse("charset")
  const style = node.attributes.get("style")
  if (style !== undefined) checkStyleAttribute(style, elementKind(node.tag, false), context.fragments)
}

function svgAttributes(node: OutputElement, context: Context): void {
  for (const name of node.attributes.keys()) {
    if (name.startsWith("on")) refuse("event_attribute")
    if (name === "src" || name === "srcset") refuse("external_source")
    // Colours come from CSS tokens; var() in presentation attributes is unverified (H10).
    if (PAINT_ATTRIBUTES.has(name)) refuse("svg_paint_attribute")
    if (name === "data-id") refuse("structural_id")
    // Shapes keep transform; on svg it would move the graphic over text.
    if (!SVG_ATTRIBUTES.has(name) || (name === "id" && !SVG_ID_TAGS.has(node.tag)) || (name === "transform" && node.tag === "svg")) {
      refuse("forbidden_attribute")
    }
  }
  const style = node.attributes.get("style")
  if (style !== undefined) checkStyleAttribute(style, elementKind(node.tag, true), context.fragments)
}

export function checkElement(node: OutputElement, context: Context): void {
  const { tag } = node
  const svg = inSvg(node)
  if (FORBIDDEN_TAGS.has(tag) || (tag === "meta" && !node.attributes.has("charset"))) refuse("forbidden_element")
  if (svg && !SVG_TAGS.has(tag)) refuse("svg_element")
  if (!svg && !htmlTag(tag, context)) refuse("forbidden_element")
  if (textParent(node) !== null) {
    if (TEXT_TAGS.has(tag) || STRUCTURAL_TAGS.has(tag) || SVG_TAGS.has(tag)) refuse("content_model")
    if (!INLINE_TAGS.has(tag)) refuse("inline_markup")
    if (tag === "a" && [...ancestors(node)].some((parent) => parent.tag === "a")) refuse("nested_anchor")
  }
  // Every value's size, before any other attribute rule.
  for (const value of node.attributes.values()) if (overCap(value)) refuse("attribute_size")
  if (svg || tag === "svg") {
    svgAttributes(node, context)
    if ((tag === "svg" || node.attributes.has("aria-hidden")) && node.attributes.get("aria-hidden") !== "true") refuse("svg_element")
  } else {
    htmlAttributes(node, context)
  }
}

// Allowed element children, or null where another phase owns the check.
function childTags(parent: OutputElement, context: Context): ReadonlySet<string> | null {
  const { tag } = parent
  if (tag === "svg" || inSvg(parent) || TEXT_TAGS.has(tag) || INLINE_TAGS.has(tag) || ["html", "head", "body"].includes(tag)) return null
  if (parent === context.main) return context.profile === "document" ? FLOW_TAGS : null
  if (context.profile === "email" && tag === "header" && parent.parent === context.main) return null
  if (isSlide(parent, context)) return new Set([...FLOW_TAGS, "aside"])
  return CHILD_TAGS.get(tag) ?? null
}

export function checkPlacement(node: OutputElement, context: Context): void {
  const { tag, parent } = node
  if (INLINE_TAGS.has(tag) && textParent(node) === null && !inSvg(node)) refuse("element_placement")
  if (context.profile === "deck" && tag === "section" && parent !== context.main) refuse("slide_structure")
  const allowed = parent !== null ? childTags(parent, context) : null
  if (allowed !== null && !allowed.has(tag)) refuse("content_model")
  const children = elementChildren(node)
  if (tag === "table" && children.slice(1).some((child) => child.tag === "thead")) refuse("content_model")
  if (tag === "figure") {
    const expected = node.attributes.has("data-chart") ? "table" : "svg"
    if (children.map((child) => child.tag).sort().join() !== ["figcaption", expected].sort().join()) refuse("content_model")
  }
  if (tag === "aside" && !node.attributes.has("data-notes")) refuse("notes_marker")
  if (isSlide(node, context) && children.filter((child) => child.tag === "aside").length > 1) refuse("notes_count")
  if (!TEXT_TAGS.has(tag) && !INLINE_TAGS.has(tag) && tag !== "title" && tag !== "style" && holdsText(node)) refuse("element_placement")
}

export function checkIds(node: OutputElement, context: Context): void {
  const { tag } = node
  if (TEXT_TAGS.has(tag) || tag === "tr" || isSlide(node, context)) {
    const id = node.attributes.get("data-id")
    if (id === undefined) refuse("missing_id")
    if (!ID_PATTERN.test(id)) refuse("invalid_id")
    if (context.seen.has(id)) refuse("duplicate_id")
    context.seen.add(id)
  }
  const svgId = node.attributes.get("id")
  if (SVG_ID_TAGS.has(tag) && svgId !== undefined) {
    if (!ID_PATTERN.test(svgId)) refuse("invalid_id")
    if (context.svgSeen.has(svgId)) refuse("duplicate_id")
    context.svgSeen.add(svgId)
  }
}

/**
 * thead, each tbody, and each run of tr children of table, in document order.
 * A rowspan never crosses a group boundary (HTML table model).
 */
export function rowGroups(table: OutputElement): OutputElement[][] {
  const groups: OutputElement[][] = []
  let run: OutputElement[] = []
  for (const child of elementChildren(table)) {
    if (child.tag === "tr") {
      run.push(child)
      continue
    }
    if (run.length > 0) groups.push(run)
    run = []
    groups.push(elementChildren(child))
  }
  if (run.length > 0) groups.push(run)
  return groups
}

export function span(cell: OutputElement, name: string): number {
  const value = cell.attributes.get(name) ?? "1"
  return SPAN_VALUE.test(value) ? Number(value) : 1
}

export function checkTable(table: OutputElement): void {
  let area = 0
  for (const group of rowGroups(table)) {
    group.forEach((row, index) => {
      for (const cell of elementChildren(row)) area += span(cell, "colspan") * Math.min(span(cell, "rowspan"), group.length - index)
    })
  }
  if (area > MAX_TABLE_AREA) refuse("table_size")
}

export function checkChart(figure: OutputElement): void {
  if (!CHART_KINDS.includes(figure.attributes.get("data-chart") ?? "")) refuse("chart_structure")
  const [caption, table] = elementChildren(figure)
  if (caption.tag !== "figcaption") refuse("chart_structure")
  for (const cell of descendants(table)) {
    if ((cell.tag === "td" || cell.tag === "th") && (cell.attributes.has("colspan") || cell.attributes.has("rowspan"))) refuse("chart_structure")
  }
  const parts = elementChildren(table)
  if (parts.map((part) => part.tag).join() !== "thead,tbody") refuse("chart_structure")
  const headRows = elementChildren(parts[0])
  const bodyRows = elementChildren(parts[1])
  if (headRows.length !== 1 || bodyRows.length === 0) refuse("chart_structure")
  const header = elementChildren(headRows[0])
  if (header.length < 2 || header.some((cell) => cell.tag !== "th")) refuse("chart_structure")
  for (const row of bodyRows) {
    const cells = elementChildren(row)
    if (cells.length !== header.length || cells.some((cell) => cell.tag !== "td")) refuse("chart_structure")
  }
  if (header.length - 1 > MAX_SERIES || bodyRows.length > MAX_CHART_ROWS) refuse("chart_size")
  for (const row of bodyRows) {
    for (const cell of elementChildren(row).slice(1)) {
      const value = flattenText(cell)
      if (value && !CHART_VALUE.test(value)) refuse("chart_value")
    }
  }
}
