// output_html_operations.py: one output_transaction_v1 batch applied in order
// to a private tree, then validated as a whole. Deleted IDs stay reserved
// until the batch ends.

import { checkControls, checkTreeControls, ContractRefusal, decodeAttribute, ID_PATTERN, LONE_SURROGATE, refuse } from "@/lib/aiw/html-contract/characters"
import { guardHolds, HTML_VOID_TAGS, scanSource, type ScanPolicy } from "@/lib/aiw/html-contract/source-scan"

import { styleDeclarations } from "./css-styles"
import { validFontFamily } from "./font-family"
import { convertFragment } from "./parse"
import { FORBIDDEN_TAGS, INLINE_TAGS, MAX_DEPTH, MAX_OPS, OP_FIELDS, SVG_SELF_CLOSING, TEXT_TAGS } from "./rules"
import { parseOutput } from "./sanitize"
import { append, createElement, descendants, elementChildren, flattenText, writeOutput, type OutputElement, type OutputNode } from "./tree"

type Op = Record<string, unknown>

const SIBLING_TAGS = new Set(["p", "li", "blockquote"])
const FONT_PROPERTIES: ReadonlyArray<readonly [string, string]> = [["family", "font-family"], ["size", "font-size"], ["weight", "font-weight"]]
const WRAPPER_END = "</div>"

// The server's reading of inline markup: its syntax guard, then the source
// guard with inline_id, which refuses every tag that is not an inline mark.
function inlineScan(length: number): ScanPolicy {
  const ids = new Set<string>()
  return {
    selfCloses: (name, tags) => SVG_SELF_CLOSING.has(name) && guardHolds(tags, "svg") > 0,
    // The first start tag is the wrapper.
    guard: ({ name, names, count }, tags) => tags.starts.length === 1 ? null
      // The guard stack already holds this link; the wrapper is a div.
      : name === "a" && guardHolds(tags, "a") > 1 ? "nested_anchor"
        : FORBIDDEN_TAGS.has(name) ? "forbidden_element"
          : !INLINE_TAGS.has(name) ? "inline_markup"
            : names.length !== count ? "duplicate_attribute" : null,
    read: ({ names, value }, tags) => {
      if (names.includes("id")) {
        if (ids.has(value("id"))) tags.parseFailure = true
        ids.add(value("id"))
      }
      return null
    },
    opens: ({ name, selfClosing }) => !HTML_VOID_TAGS.has(name) && !selfClosing,
    end: (name, start) => start === length - WRAPPER_END.length || INLINE_TAGS.has(name) ? null : "inline_markup",
    declaration: () => "inline_markup",
  }
}

// output_html_operations.py's _replace_inline.
function replaceInline(node: OutputElement, markup: unknown): void {
  if (typeof markup !== "string") refuse("op_shape")
  if (LONE_SURROGATE.test(markup)) refuse("utf8")
  checkControls(markup)
  // A wrapper keeps whitespace-only leading text, which fragment parsing drops.
  const wrapped = `<div>${markup}${WRAPPER_END}`
  const tags = scanSource(wrapped, decodeAttribute, inlineScan(wrapped.length))
  if (tags.early !== null) refuse(tags.early)
  if (tags.guard !== null) refuse(tags.guard)
  if (tags.parseFailure) refuse("inline_markup")
  const parsed = new DOMParser().parseFromString(wrapped, "text/html")
  checkTreeControls(parsed)
  const fragment = convertFragment(parsed.body.firstElementChild!, tags)
  node.children = []
  for (const child of fragment.children) append(node, child)
}

function fontValue(field: string, value: unknown): string | null {
  if (value === null) return null
  if (field === "family") {
    if (validFontFamily(value)) return value
    refuse("font_style")
  }
  if (typeof value !== "number" || !Number.isInteger(value)) refuse("font_style")
  if (field === "size" && value >= 10 && value <= 96) return `${value}px`
  if (field === "weight" && value >= 100 && value <= 900 && value % 100 === 0) return String(value)
  refuse("font_style")
}

function setFont(target: OutputElement, op: Op): void {
  let declarations = styleDeclarations(target.attributes.get("style") ?? "").map((declaration) => [declaration.name, declaration.raw])
  for (const [field, property] of FONT_PROPERTIES) {
    if (!(field in op)) continue
    const value = fontValue(field, op[field])
    let matches = declarations.filter((entry) => entry[0].toLowerCase() === property)
    if (value !== null && matches.length > 0) {
      matches[0][1] = value
      matches = matches.slice(1)
    } else if (value !== null) {
      declarations.push([property, value])
    }
    declarations = declarations.filter((entry) => !matches.includes(entry))
  }
  if (declarations.length > 0) target.attributes.set("style", declarations.map(([name, value]) => `${name}:${value}`).join(";"))
  else target.attributes.delete("style")
}

function claim(id: unknown, used: Set<string>): string {
  if (typeof id !== "string" || !ID_PATTERN.test(id)) refuse("invalid_id")
  if (used.has(id)) refuse("duplicate_id")
  used.add(id)
  return id
}

// The table and its body rows, or a refusal when row operations do not apply.
function bodyRows(target: OutputElement): [OutputElement, OutputElement[]] {
  if (target.tag !== "tr" || target.parent?.tag === "thead") refuse("row_target")
  let table = target.parent!
  while (table.tag !== "table") table = table.parent!
  const rows = [...descendants(table)]
  for (const cell of rows) {
    if ((cell.tag === "td" || cell.tag === "th") && (cell.attributes.has("colspan") || cell.attributes.has("rowspan"))) refuse("table_span")
  }
  return [table, rows.filter((row) => row.tag === "tr" && row.parent?.tag !== "thead")]
}

// An edit may not nest elements deeper than libxml2 reads back.
function checkDepth(node: OutputElement): void {
  let depth = 1
  for (let parent = node.parent; parent !== null; parent = parent.parent) depth += 1
  const pending: Array<readonly [OutputElement, number]> = [[node, depth]]
  for (let item = pending.pop(); item !== undefined; item = pending.pop()) {
    const [current, level] = item
    if (level > MAX_DEPTH) refuse("inline_markup")
    for (const child of elementChildren(current)) pending.push([child, level + 1])
  }
}

// lxml's addnext: the new element follows the target's tail text.
function addNext(target: OutputElement, node: OutputElement): void {
  const siblings = target.parent!.children
  let index = siblings.indexOf(target) + 1
  while (index < siblings.length && siblings[index].type === "text") index += 1
  node.parent = target.parent
  siblings.splice(index, 0, node)
}

function apply(op: Op, target: OutputElement, index: Map<string, OutputElement>, used: Set<string>): void {
  const { kind } = op
  if ((kind === "set_text" || kind === "set_font") && !TEXT_TAGS.has(target.tag)) refuse("text_target")
  if ((kind === "insert_sibling" || kind === "delete_element") && (!SIBLING_TAGS.has(target.tag) || target.attributes.has("data-field"))) {
    refuse("sibling_target")
  }
  if (kind === "set_text") {
    if (typeof op.expected_text !== "string") refuse("op_shape")
    if (op.expected_text !== flattenText(target)) refuse("expected_text")
    replaceInline(target, op.html)
    checkDepth(target)
  } else if (kind === "set_font") {
    setFont(target, op)
  } else if (kind === "insert_sibling") {
    const added = createElement(target.tag, [["data-id", claim(op.id, used)]])
    replaceInline(added, op.html)
    addNext(target, added)
    checkDepth(added)
    index.set(op.id as string, added)
  } else if (kind === "insert_row") {
    const [table] = bodyRows(target)
    let columns = 0
    for (const row of descendants(table)) if (row.tag === "tr") columns = Math.max(columns, elementChildren(row).length)
    const { cells } = op
    if (!Array.isArray(cells) || !cells.every((cell) => typeof cell === "object" && cell !== null && !Array.isArray(cell) &&
        Object.keys(cell).sort().join() === "html,id")) {
      refuse("op_shape")
    }
    if (cells.length !== columns) refuse("row_cells")
    const row = createElement("tr", [["data-id", claim(op.id, used)]])
    const template = elementChildren(target)
    cells.forEach((cell: Op, position) => {
      const element = createElement(template[position]?.tag ?? "td", [["data-id", claim(cell.id, used)]])
      append(row, element)
      replaceInline(element, cell.html)
      index.set(cell.id as string, element)
    })
    addNext(target, row)
    for (const cell of elementChildren(row)) checkDepth(cell)
    index.set(op.id as string, row)
  } else {
    const parent = target.parent!
    if (kind === "delete_row") {
      // A row in a tbody is the last when its tbody has no other row, so no empty tbody is
      // left; a tr child of table is the last when the table has no other body row.
      const rows = bodyRows(target)[1]
      if ((parent.tag === "table" ? rows : elementChildren(parent)).length === 1) refuse("last_row")
    }
    if (target.tag === "li" && parent.children.filter((child: OutputNode) => child.type === "element" && child.tag === "li").length === 1) refuse("last_list_item")
    // Removing the element keeps its tail text in place, as lxml's drop_tree does.
    for (const node of descendants(target)) {
      const id = node.attributes.get("data-id")
      if (id !== undefined) index.delete(id)
    }
    parent.children.splice(parent.children.indexOf(target), 1)
  }
}

export type OutputOpsResult = { canonical: string; rule: null } | { canonical: null; rule: string }

function applyOps(source: string, ops: unknown): string {
  if (!Array.isArray(ops)) refuse("op_shape")
  if (ops.length > MAX_OPS) refuse("op_count")
  const { root } = parseOutput(source)
  const index = new Map<string, OutputElement>()
  for (const node of descendants(root)) {
    const id = node.attributes.get("data-id")
    if (id !== undefined) index.set(id, node)
  }
  const used = new Set(index.keys())
  for (const op of ops) {
    const mapping = typeof op === "object" && op !== null && !Array.isArray(op) ? (op as Op) : null
    const kind = mapping?.kind
    const targetId = mapping?.[kind === "insert_sibling" || kind === "insert_row" ? "after_id" : "id"]
    if (mapping === null || typeof kind !== "string" || !OP_FIELDS.has(kind) || typeof targetId !== "string") refuse("op_shape")
    const [allowed, required] = OP_FIELDS.get(kind)!
    const keys = Object.keys(mapping)
    if (!keys.every((key) => allowed.has(key)) || ![...required].every((key) => keys.includes(key)) ||
        (kind === "set_font" && !FONT_PROPERTIES.some(([field]) => keys.includes(field)))) {
      refuse("op_shape")
    }
    const target = index.get(targetId)
    if (target === undefined) refuse("unknown_element")
    apply(mapping, target, index, used)
  }
  // The stored bytes, not only the edited tree, must read back.
  return parseOutput(writeOutput(root)).canonical
}

/**
 * output_html_operations.py's apply_ops: applies one batch in order and
 * answers the canonical file, or the first failing rule. Like readOutput, it
 * runs on the client only.
 */
export function applyOutputOps(source: string, ops: unknown): OutputOpsResult {
  try {
    return { canonical: applyOps(source, ops), rule: null }
  } catch (error) {
    if (error instanceof ContractRefusal) return { canonical: null, rule: error.rule }
    throw error
  }
}
