// output_html_v1's reading of the source: the shared source pass with this
// format's source guard (output_html.py's _SyntaxGuard and _SourceGuard), and
// the places where libxml2 and the browser build different trees for this vocabulary.

import { guardHolds, HTML_VOID_TAGS, LIBXML_CLOSES_PARAGRAPH, TABLE_CONTEXT, TABLE_PARTS, type ScannedTag, type ScanPolicy, type SourceTags } from "@/lib/aiw/html-contract/source-scan"

import { FORBIDDEN_TAGS, INLINE_TAGS, STRUCTURAL_TAGS, SVG_SELF_CLOSING, SVG_TAGS, TEXT_TAGS } from "./rules"

const HEADINGS = new Set(["h1", "h2", "h3", "h4", "h5", "h6"])
// The current elements libxml2 2.14 closes before these start tags, besides a
// paragraph and a list item (source-scan.ts), found by parsing each tag name
// after each element of this vocabulary.
const LIBXML_CLOSES: ReadonlyMap<string, ReadonlySet<string>> = new Map([
  ...[...HEADINGS].map((tag): [string, ReadonlySet<string>] => [tag, new Set(["fieldset", "form", "li", "p", "table"])]),
  ["td", new Set(["tbody", "td", "tfoot", "th", "tr"])], ["th", new Set(["tbody", "td", "tfoot", "th", "tr"])],
  ["a", new Set(["a", "fieldset", "table", "td", "th"])], ["span", new Set(["td", "th"])],
  ["ul", new Set(["address", "form", "menu", "pre"])], ["ol", new Set(["form"])],
  ["b", new Set(["center", "p", "td", "th"])], ["i", new Set(["center", "p", "td", "th"])], ["u", new Set(["p", "td", "th"])],
  ["font", new Set(["center", "td", "th"])], ...["s", "small", "big", "tt", "strike"].map((tag): [string, ReadonlySet<string>] => [tag, new Set(["p"])]),
  ["thead", new Set(["tbody", "tfoot"])], ["tbody", new Set(["tbody", "tfoot"])], ["tr", new Set(["tbody", "tfoot", "tr"])],
])
// Of those, the closes the browser does not make: it keeps these open.
export const BROWSER_KEEPS = new Set([...HEADINGS, "ul", "ol"])
// The HTML parser closes a paragraph in button scope before these start tags.
const BROWSER_CLOSES_PARAGRAPH = new Set([
  "address", "article", "aside", "blockquote", "center", "details", "dialog", "dir", "div", "dl", "fieldset", "figcaption", "figure",
  "footer", "header", "hgroup", "main", "menu", "nav", "ol", "p", "search", "section", "summary", "ul", ...HEADINGS, "pre", "listing",
  "form", "li", "dd", "dt", "plaintext", "table", "hr", "xmp",
])
const BUTTON_SCOPE = new Set(["applet", "caption", "html", "table", "td", "th", "marquee", "object", "template", "button", "foreignobject", "desc", "title"])
// HTML's special elements that end the browser's search for an open list item.
const SPECIAL = new Set([
  "applet", "area", "article", "aside", "base", "basefont", "bgsound", "blockquote", "body", "br", "button", "caption", "center",
  "col", "colgroup", "dd", "details", "dir", "dl", "dt", "embed", "fieldset", "figcaption", "figure", "footer", "form", "frame",
  "frameset", ...HEADINGS, "head", "header", "hgroup", "hr", "html", "iframe", "img", "input", "keygen", "li", "link", "listing",
  "main", "marquee", "menu", "meta", "nav", "noembed", "noframes", "noscript", "object", "ol", "param", "plaintext", "pre",
  "script", "search", "section", "select", "source", "style", "summary", "table", "tbody", "td", "template", "textarea", "tfoot",
  "th", "thead", "title", "tr", "track", "ul", "wbr", "xmp",
])
// Start tags that end SVG content in the browser; libxml2 keeps them inside svg.
const SVG_BREAKOUT = new Set([
  "b", "big", "blockquote", "body", "br", "center", "code", "dd", "div", "dl", "dt", "em", "embed", ...HEADINGS, "head", "hr", "i",
  "img", "li", "listing", "menu", "meta", "nobr", "ol", "p", "pre", "ruby", "s", "small", "span", "strong", "strike", "sub", "sup",
  "table", "tt", "u", "ul", "var",
])
// Elements the browser keeps where they are written in a table.
const IN_TABLE = new Set(["style", "script", "template", "form", "input"])
// The start tags before which libxml2 2.14 closes an open head and supplies a
// body, found by parsing each tag name after <head><meta>. It keeps every
// other tag in the head, where the browser starts the body.
const LIBXML_BODY_TAGS = new Set([
  "a", "abbr", "address", "b", "bdo", "blockquote", "br", "cite", "code", "dd", "dfn", "div", "dl", "dt", "em", "fieldset", "form",
  ...HEADINGS, "hr", "i", "iframe", "img", "kbd", "li", "map", "menu", "ol", "p", "pre", "q", "s", "samp", "small", "span", "strong",
  "sub", "sup", "table", "u", "ul", "var", "center", "font", "big", "tt", "strike", "frameset", "dir", "listing", "xmp",
])
// Elements both parsers keep in the head.
const HEAD_ELEMENTS = new Set(["meta", "title", "style", "script", "link", "base", "noscript", "template"])
// Refused elements that make the browser parse their content, or the table around them, differently.
const BROWSER_RESHAPES = new Set(["select", "math", "caption", "colgroup", "col", "tfoot", "frameset", "frame"])

function paragraphInScope(open: readonly string[]): boolean {
  for (let index = open.length - 1; index >= 0; index -= 1) {
    if (open[index] === "p") return true
    if (BUTTON_SCOPE.has(open[index])) return false
  }
  return false
}

function listItemOpen(open: readonly string[]): boolean {
  for (let index = open.length - 1; index >= 0; index -= 1) {
    if (open[index] === "li") return true
    if (SPECIAL.has(open[index]) && open[index] !== "address" && open[index] !== "div" && open[index] !== "p") return false
  }
  return false
}

export type OutputScanPolicy = ScanPolicy & {
  // The start index of the first moved element, and the server's check phase that refuses it.
  movedAt: () => number | null
  movedInPlacement: () => boolean
  // The start tags before which libxml2 closed a heading or list the browser keeps open.
  repairs: () => readonly number[]
  // Where text that is not blank is written directly in a table; the browser moves it before the table.
  tableText: () => ReadonlyArray<readonly [number, number]>
}

/** output_html.py's source guard and libxml2's reading of this format's markup, for one source. */
export function outputScanPolicy(): OutputScanPolicy {
  let profile: string | null = null
  let movedAt: number | null = null
  let placement = false
  let movedInPlacement = false
  const repairs: number[] = []
  const tableText: Array<readonly [number, number]> = []
  const ids = new Set<string>()
  const htmlTag = (name: string) => !FORBIDDEN_TAGS.has(name) && (TEXT_TAGS.has(name) || INLINE_TAGS.has(name) || STRUCTURAL_TAGS.has(name) ||
    ["html", "head", "body", "meta", "title", "style", "main", "svg"].includes(name)) && (name !== "aside" || profile === "deck")
  // check_element for a block that libxml2 keeps inside a text element.
  const inText = (name: string) => !htmlTag(name) ? "forbidden_element"
    : TEXT_TAGS.has(name) || STRUCTURAL_TAGS.has(name) || SVG_TAGS.has(name) ? "content_model" : "inline_markup"
  return {
    selfCloses: (name, tags) => SVG_SELF_CLOSING.has(name) && guardHolds(tags, "svg") > 0,
    guard: ({ name, names, count }, tags) =>
      // The guard stack already holds this link.
      name === "a" && guardHolds(tags, "a") > 1 ? "nested_anchor"
        : FORBIDDEN_TAGS.has(name) ? "forbidden_element"
          : names.length !== count ? "duplicate_attribute" : null,
    impliesBody: (name, tags) => !tags.headOpen || (tags.open.at(-1) === "head" && LIBXML_BODY_TAGS.has(name)),
    read: (tag, tags) => {
      placement = false
      const rule = readTag(tag, tags)
      if (rule !== null && tags.moved === null) {
        movedAt = tags.starts.length - 1
        movedInPlacement = placement
      }
      return rule
    },
    text: (text, start, tags) => {
      if (TABLE_CONTEXT.has(tags.open.at(-1) ?? "")) tableText.push([start, start + text.length])
      return null
    },
    opens: ({ name, selfClosing }) => !HTML_VOID_TAGS.has(name) && !selfClosing,
    movedAt: () => movedAt,
    movedInPlacement: () => movedInPlacement,
    repairs: () => repairs,
    tableText: () => tableText,
  }

  function readTag({ name, names, value }: ScannedTag, tags: SourceTags): string | null {
    if (name === "html" && tags.starts.length === 1) profile = value("data-profile")
    // libxml2 refuses a repeated id value while it parses.
    if (names.includes("id")) {
      if (ids.has(value("id"))) tags.parseFailure = true
      ids.add(value("id"))
    }
    const open = tags.open
    if (tags.headOpen && open.at(-1) === "head" && !HEAD_ELEMENTS.has(name)) return "head_structure"
    let rule: string | null = null
    for (let current = open.at(-1); current !== undefined; current = open.at(-1)) {
      const closes = (current === "p" && LIBXML_CLOSES_PARAGRAPH.has(name)) || (current === "li" && name === "li") || LIBXML_CLOSES.get(current)?.has(name)
      if (!closes) break
      // The browser keeps a refused inline element open, and the server refuses it anyway.
      if (!htmlTag(current) && (name === "p" || name === "center")) rule ??= "forbidden_element"
      // The browser nests this element in the heading or list; the tree moves it out again.
      if (BROWSER_KEEPS.has(current) && repairs.at(-1) !== tags.starts.length - 1) repairs.push(tags.starts.length - 1)
      // The browser keeps the link open and reopens it after the table.
      if (current === "a" && (name === "table" || name === "fieldset")) rule ??= "source_repaired"
      open.pop()
    }
    if (rule !== null) return rule
    if (open.includes("svg") && (SVG_BREAKOUT.has(name) || (name === "font" && names.some((attribute) => ["color", "face", "size"].includes(attribute))))) {
      return FORBIDDEN_TAGS.has(name) || (name === "meta" && !names.includes("charset")) ? "forbidden_element" : "svg_element"
    }
    if (BROWSER_RESHAPES.has(name)) return "forbidden_element"
    // The placement phase refuses these, unless a text element holds them.
    placement = !open.some((element) => TEXT_TAGS.has(element))
    if (TABLE_PARTS.has(name) && tags.openTables === 0) return "content_model"
    // The browser moves an element written directly in a table before the table.
    if (TABLE_CONTEXT.has(open.at(-1) ?? "") && !TABLE_PARTS.has(name) && !IN_TABLE.has(name)) {
      if (!htmlTag(name)) placement = false
      return !htmlTag(name) ? "forbidden_element" : INLINE_TAGS.has(name) ? "element_placement" : "content_model"
    }
    // The browser adds a row around a cell written directly in a table or row group.
    if ((name === "td" || name === "th") && ["table", "thead", "tbody"].includes(open.at(-1) ?? "")) return "content_model"
    placement = false
    // The browser closes the cell or row that libxml2 keeps the new row in.
    if (["tr", "thead", "tbody"].includes(name) && !TABLE_CONTEXT.has(open.at(-1) ?? "")) return "content_model"
    if (BROWSER_CLOSES_PARAGRAPH.has(name) && paragraphInScope(open)) return inText(name)
    if (name === "li" && listItemOpen(open)) return inText(name)
    if (HEADINGS.has(name) && HEADINGS.has(open.at(-1) ?? "")) return inText(name)
    if (name === "a" && open.includes("a")) return "nested_anchor"
    return null
  }
}
