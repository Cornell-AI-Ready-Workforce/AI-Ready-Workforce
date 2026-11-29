// The browser half of the output_html_v1 contract (architecture/output-html-v1.md):
// output_html.py's rules, checked again before a file reaches the DOM, in the
// server's order, so a refusal names the server's first failing rule. Any
// refusal refuses the whole file; nothing renders partially. The browser
// reports only that rule, without the Assistant's list of further violations.
// Where the browser cannot build libxml2's tree for a source, it refuses with
// source_repaired, a rule the server never returns.

import { checkControls, checkTreeControls, ContractRefusal, decodeAttribute, hasControlCharacter, LONE_SURROGATE, refuse, strip } from "@/lib/aiw/html-contract/characters"
import { documentFrame, type DocumentFrame } from "@/lib/aiw/html-contract/libxml-writer"
import { scanSource, type SourceTags } from "@/lib/aiw/html-contract/source-scan"

import { checkStylesheet } from "./css-styles"
import { checkChart, checkElement, checkIds, checkPlacement, checkTable, type Context } from "./elements"
import { convertDocument, holdTableText, TABLE_TEXT_MARKER, type TableText } from "./parse"
import { EMAIL_FIELDS, LAYOUTS, MAX_BYTES, PROFILES, REQUIRED_EMAIL_FIELDS, SVG_ID_TAGS } from "./rules"
import { outputScanPolicy, type OutputScanPolicy } from "./source-policy"
import { extractOutputText, renderOutputMarkdown, type OutputTextV1 } from "./text"
import { ancestors, descendants, elementChildren, utf8Length, writeOutput, type OutputElement } from "./tree"

export type OutputProfile = "document" | "email" | "deck"

export type SanitizedOutput = {
  profile: OutputProfile
  // The file as the server stores it; the size guard applies to its UTF-8 bytes.
  canonical: string
  // The validated tree, as lxml holds it.
  root: OutputElement
  text: OutputTextV1
  markdown: string
  // The head's stylesheet text, or "" without one.
  css: string
}

export type OutputReading = { output: SanitizedOutput; rule: null } | { output: null; rule: string }

function checkEmail(main: OutputElement): void {
  const children = elementChildren(main)
  if (children.map((child) => child.tag).join() !== "header,section" || !children[0].attributes.has("data-email") || !children[1].attributes.has("data-body")) {
    refuse("email_structure")
  }
  const names: string[] = []
  for (const field of elementChildren(children[0])) {
    const name = field.attributes.get("data-field")
    if (field.tag !== "p" || name === undefined || !EMAIL_FIELDS.includes(name)) refuse("email_structure")
    names.push(name)
  }
  const ordered = [...new Set(names)].sort((one, other) => EMAIL_FIELDS.indexOf(one) - EMAIL_FIELDS.indexOf(other))
  if (names.join() !== ordered.join() || !REQUIRED_EMAIL_FIELDS.every((name) => names.includes(name))) refuse("email_structure")
}

function checkSlides(main: OutputElement): void {
  const slides = elementChildren(main)
  if (slides.length === 0) refuse("slide_structure")
  slides.forEach((slide, index) => {
    if (slide.tag !== "section") refuse("content_model")
    if (!slide.attributes.has("data-slide")) refuse("slide_structure")
    if (slide.attributes.get("data-slide") !== String(index + 1)) refuse("slide_sequence")
    const layout = slide.attributes.get("data-layout")
    if (layout !== undefined && !LAYOUTS.has(layout)) refuse("slide_layout")
  })
}

function checkRootAttributes(root: OutputElement): OutputProfile {
  if (root.attributes.get("data-doc-version") !== "1") refuse("doc_version")
  const profile = root.attributes.get("data-profile")
  if (profile === undefined || !PROFILES.includes(profile)) refuse("doc_profile")
  return profile as OutputProfile
}

// output_html_elements.py's check_document_meta: a document's one meta line is
// a p[data-meta] directly after an h1 (owner pick M3). Comments and whitespace
// may come between them; any other text may not.
function checkDocumentMeta(root: OutputElement, profile: OutputProfile): void {
  const markers = [...descendants(root)].filter((node) => node.attributes.has("data-meta"))
  if (markers.length === 0) return
  const node = markers[0]
  const siblings = node.parent?.children ?? []
  let index = siblings.lastIndexOf(node) - 1
  let before = siblings[index]
  while (before?.type === "comment" || (before?.type === "text" && !strip(before.data))) before = siblings[--index]
  if (profile !== "document" || markers.length !== 1 || node.tag !== "p" || before?.type !== "element" || before.tag !== "h1") refuse("doc_meta")
}

// output_html.py's _check_root after the sibling and character checks.
function checkRoot(root: OutputElement): [OutputProfile, OutputElement] {
  if (root.tag !== "html" || elementChildren(root).map((child) => child.tag).join() !== "head,body") refuse("document_structure")
  const profile = checkRootAttributes(root)
  const [head, body] = elementChildren(root)
  const tags = elementChildren(head).map((child) => child.tag)
  if (tags.filter((tag) => tag === "style").length > 1) refuse("style_count")
  if (tags.filter((tag) => tag !== "style").sort().join() !== "meta,title") refuse("head_structure")
  for (const node of descendants(root)) {
    // Elements inside an svg are SVG checks (svg_element), not head structure.
    if (["meta", "title", "style"].includes(node.tag) && node.parent !== head && ![...ancestors(node)].some((parent) => parent.tag === "svg")) {
      refuse("head_structure")
    }
  }
  if (elementChildren(body).map((child) => child.tag).join() !== "main") refuse("doc_root")
  const main = elementChildren(body)[0]
  const [marker, other] = profile === "deck" ? ["data-deck", "data-doc"] : ["data-doc", "data-deck"]
  if (!main.attributes.has(marker) || main.attributes.has(other)) refuse("doc_root")
  if (profile === "email") checkEmail(main)
  if (profile === "deck") checkSlides(main)
  checkDocumentMeta(root, profile)
  return [profile, main]
}

type Checked = { profile: OutputProfile; main: OutputElement; fragments: Map<string, string>; css: string }

// validate_output's root and stylesheet phases.
function checkDocument(root: OutputElement): Checked {
  const [profile, main] = checkRoot(root)
  const head = elementChildren(root)[0]
  const fragments = new Map<string, string>()
  for (const node of descendants(root)) {
    const kind = SVG_ID_TAGS.get(node.tag)
    const id = node.attributes.get("id")
    if (kind !== undefined && id !== undefined && !fragments.has(id)) fragments.set(id, kind)
  }
  const style = elementChildren(head).find((child) => child.tag === "style")
  const firstChild = style?.children[0]
  const css = firstChild?.type === "text" ? firstChild.data : ""
  checkStylesheet(css, profile, fragments)
  return { profile, main, fragments, css }
}

/** output_html.py's validate_output on a tree; answers the profile and the canonical file. */
export function validateOutputTree(root: OutputElement): { profile: OutputProfile; canonical: string; css: string } {
  const { profile, main, fragments, css } = checkDocument(root)
  const nodes = [...descendants(root)]
  const context: Context = { profile, main, fragments, seen: new Set(), svgSeen: new Set() }
  for (const phase of [checkElement, checkPlacement, checkIds]) for (const node of nodes) phase(node, context)
  for (const node of nodes) {
    if (node.tag === "figure" && node.attributes.has("data-chart")) checkChart(node)
    if (node.tag === "table") checkTable(node)
  }
  // The size guard measures canonical UTF-8 bytes, not the input (H14).
  const canonical = writeOutput(root)
  if (utf8Length(canonical) > MAX_BYTES) refuse("file_size")
  return { profile, canonical, css }
}

// The browser built another tree than libxml2: around an element libxml2
// keeps where the browser moves it (rule from the scan), or where the
// browser's tree does not pair with the source (source_repaired). The
// server's earlier phases come first. An element moved inside main leaves the
// root and the stylesheet as they are, and the elements written before it are
// where the browser put them.
function refuseDiverged(rule: string, parsed: Document, tags: SourceTags, frame: DocumentFrame, policy: OutputScanPolicy, held: TableText): never {
  const movedAt = policy.movedAt()
  // The moved element's content stays in place, so its new place cannot fail the root checks.
  const { root: lenient, indexes } = convertDocument(parsed, tags, frame, { repairs: policy.repairs(), held, lenient: true, splice: movedAt ?? undefined })
  if (rule === "head_structure") {
    checkRootAttributes(lenient)
  } else {
    const { profile, main, fragments } = checkDocument(lenient)
    const context: Context = { profile, main, fragments, seen: new Set(), svgSeen: new Set() }
    // A placement-phase rule comes after the whole element phase and the placement of the elements before it.
    const placement = policy.movedInPlacement()
    const before = (node: OutputElement) => (indexes.get(node) ?? Infinity) < (movedAt ?? 0)
    for (const node of descendants(lenient)) if (placement || before(node)) checkElement(node, context)
    if (placement) for (const node of descendants(lenient)) if (before(node)) checkPlacement(node, context)
  }
  refuse(rule)
}

/**
 * output_html.py's parse_output: the source's encoding, characters and syntax,
 * libxml2's strict parse, the tree's characters, validate_output, then the
 * source guard. Throws ContractRefusal.
 */
export function parseOutput(source: string): SanitizedOutput {
  if (LONE_SURROGATE.test(source)) refuse("utf8")
  checkControls(source)
  const policy = outputScanPolicy()
  const tags = scanSource(source, decodeAttribute, policy)
  if (tags.early !== null) refuse(tags.early)
  // output_html.py reads the source guard again when the parse fails.
  if (tags.parseFailure) refuse(tags.guard ?? "html_input")
  // The browser moves text written directly in a table before the table;
  // libxml2 keeps it in place, so the browser reads it as a comment there.
  const held = holdTableText(source, policy.tableText())
  const parsed = new DOMParser().parseFromString(held.source, "text/html")
  checkTreeControls(parsed, TABLE_TEXT_MARKER)
  if (held.texts.some(hasControlCharacter)) refuse("control_character")
  if (tags.afterHtml) refuse("document_siblings")
  // The browser always supplies a head and a body and keeps html's children to
  // them; libxml2 supplies a head only for head content, a body only for body
  // content, and places content written after </body> beside them.
  if (!tags.head || tags.htmlChild || (!tags.body && tags.bodyEnd === null)) refuse("document_structure")
  const frame = documentFrame(source, tags)
  let rule = tags.moved
  let root: OutputElement | null = null
  if (rule === null) {
    try {
      root = convertDocument(parsed, tags, frame, { repairs: policy.repairs(), held }).root
    } catch (error) {
      if (!(error instanceof ContractRefusal)) throw error
      rule = error.rule
    }
  }
  if (root === null) refuseDiverged(rule!, parsed, tags, frame, policy, held)
  const { profile, canonical, css } = validateOutputTree(root)
  if (tags.guard !== null) refuse(tags.guard)
  const text = extractOutputText(root)
  return { profile, canonical, root, text, markdown: renderOutputMarkdown(text), css }
}

/**
 * Validates an output_html_v1 file; the rule names the first violation. It
 * parses with the browser's DOMParser, so a server render must keep the
 * output client-only.
 */
export function readOutput(html: string): OutputReading {
  if (typeof DOMParser === "undefined") {
    throw new Error("readOutput needs the browser DOMParser: render an output file on the client only")
  }
  try {
    return { output: parseOutput(html), rule: null }
  } catch (error) {
    if (error instanceof ContractRefusal) return { output: null, rule: error.rule }
    throw error
  }
}
