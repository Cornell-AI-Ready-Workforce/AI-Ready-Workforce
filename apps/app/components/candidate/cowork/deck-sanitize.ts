// The client half of the deck contract (architecture/deck-html-v1.md):
// deck_html.py's rules, checked again before a deck reaches the
// DOM, in deck_html.py's order, so a refusal names the server's rule. Any
// violation refuses the whole deck; nothing renders partially.

import { checkControls, checkTreeControls, ContractRefusal, decodeAttribute, HREF_PATTERN, ID_PATTERN, LONE_SURROGATE, PY_SPACE, PY_SPACE_CHARACTER, refuse, strip } from "@/lib/aiw/html-contract/characters"
import { attributeHtml, documentFrame, escapeText, writeFrame } from "@/lib/aiw/html-contract/libxml-writer"
import { CLOSES_PARAGRAPH, IMPLIED_TAGS, scanSource, TABLE_CONTEXT, TABLE_PARTS, type ScanPolicy, type SourceTags } from "@/lib/aiw/html-contract/source-scan"

import { flattenDeckText } from "./deck-selection"

const MAX_BYTES = 32768
const ELEMENT_NODE = 1
const TEXT_NODE = 3
const COMMENT_NODE = 8

// deck_html.py's tag and attribute vocabulary.
const TEXT_TAGS = new Set(["h1", "h2", "h3", "p", "li", "td", "th", "figcaption", "aside"])
const WRAPPER_TAGS = new Set(["div", "table", "thead", "tbody", "tr", "ul", "ol", "figure"])
const INLINE_TAGS = new Set(["strong", "em", "br", "a"])
const FORBIDDEN_TAGS = new Set([
  "script", "iframe", "object", "embed", "form", "link", "img", "svg",
  "video", "audio", "input", "button", "template", "slot", "base",
])
const ALLOWED_TAGS = new Set([
  ...TEXT_TAGS, ...WRAPPER_TAGS, ...INLINE_TAGS, "html", "head", "body", "meta", "title", "style", "main", "section",
])
const FLOW_TAGS = ["h1", "h2", "h3", "p", "div", "ul", "ol", "table", "figure"]
const ROW = new Set(["tr"])
// The element children each element may hold; a text element and an inline
// mark hold only inline marks. Maps, so a tag such as "constructor" finds nothing.
const CHILD_TAGS: ReadonlyMap<string, ReadonlySet<string>> = new Map([
  ["main", new Set(["section"])],
  ["section", new Set([...FLOW_TAGS, "aside"])],
  ["div", new Set(FLOW_TAGS)],
  ["ul", new Set(["li"])],
  ["ol", new Set(["li"])],
  ["table", new Set(["thead", "tbody", "tr"])],
  ["thead", ROW],
  ["tbody", ROW],
  ["tr", new Set(["td", "th"])],
  ["figure", new Set(["figcaption"])],
  ...[...TEXT_TAGS, ...INLINE_TAGS].map((tag): [string, ReadonlySet<string>] => [tag, INLINE_TAGS]),
])
const TEXT_ATTRIBUTES = new Set(["data-id", "style"])
const CELL_ATTRIBUTES = new Set([...TEXT_ATTRIBUTES, "colspan", "rowspan"])
// Every element may also carry class.
const ATTRIBUTES: ReadonlyMap<string, ReadonlySet<string>> = new Map([
  ["html", new Set(["lang", "data-deck-version"])],
  ["meta", new Set(["charset"])],
  ["main", new Set(["data-deck"])],
  ["section", new Set(["data-slide", "data-id", "data-layout"])],
  ["a", new Set(["href"])],
  ...[...TEXT_TAGS].map((tag): [string, ReadonlySet<string>] => [tag, TEXT_ATTRIBUTES]),
  ["aside", new Set([...TEXT_ATTRIBUTES, "data-notes"])],
  ["td", CELL_ATTRIBUTES],
  ["th", CELL_ATTRIBUTES],
])
const LAYOUTS = new Set(["title", "bullets", "two-column", "table", "image"])
// Python's \w in deck_html.py: letters, digits and underscore in any script.
const TOKEN_PATTERN = /^--deck-[\p{L}\p{N}_-]+$/u
const FONT_VALUE = new RegExp(`^var\\(${PY_SPACE}*(--deck-[\\p{L}\\p{N}_-]+)${PY_SPACE}*\\)$`, "u")
const FONT_TOKEN_PREFIXES = new Map([["font-family", "--deck-font-"], ["font-size", "--deck-size-"], ["font-weight", "--deck-weight-"]])
// The browser also closes the paragraph before these; libxml2 nests them in it.
const BROWSER_CLOSES_PARAGRAPH = new Set(["aside", "figure", "figcaption", "section", "main"])
const HEX_DIGIT = /[0-9a-fA-F]/

export type DeckSlide = { number: number; notes: string | null }

export type SanitizedDeck = {
  // The deck's style element with :root rewritten to :host.
  css: string
  // The validated body; it holds only main[data-deck], so the deck's body rule applies in a shadow root.
  body: HTMLElement
  slides: DeckSlide[]
  // The --deck-… tokens declared on :root, with their values, in declaration order.
  tokens: ReadonlyMap<string, string>
  // The file as deck_html.py stores it; the size limit applies to its UTF-8 bytes.
  canonical: string
  // Where main[data-deck] starts and ends in canonical.
  canonicalMain: readonly [number, number]
  marks: DeckMarks
}

export type DeckReading = { deck: SanitizedDeck; rule: null } | { deck: null; rule: string }

// ---- CSS ------------------------------------------------------------------
// A port of deck_html.py's stylesheet checks (_css_scan, _css_rules,
// _declarations, _check_text_css, _stylesheet, _font_style), so the browser
// refuses what the API refuses, with the same rule. Change them together.

const CSS_FUNCTIONS = ["url", "image-set", "-webkit-image-set", "expression", "src", "image"]
const COUNTER_PROPERTIES = new Set(["counter-reset", "counter-increment", "counter-set"])
const TEXT_CSS_RULES = new Set(["css_content", "css_counter", "css_attr"])
const SIZE_PROPERTIES = new Set(["font-size", "width", "height", "max-width", "max-height"])
const OFF_CANVAS_PROPERTIES = new Set(["left", "right", "top", "bottom", "inset", "text-indent", "transform", "translate"])
const ZERO_SIZE = /^[+-]?(?:0+(?:\.0*)?|\.0+)(?:[a-z]+|%)?$/
const LITERAL_VALUE = /^(?:[a-z]+|(?:rgb|hsl)a?\([\d.,%+ /-]+\))$/
const CSS_WIDE_KEYWORDS = new Set(["inherit", "initial", "unset", "revert", "currentcolor"])
const RGB = new RegExp(`^rgb\\(${PY_SPACE}*(\\d{1,3})${PY_SPACE}*[, ]${PY_SPACE}*(\\d{1,3})${PY_SPACE}*[, ]${PY_SPACE}*(\\d{1,3})${PY_SPACE}*\\)$`, "u")
const NAMED_COLORS = new Map([["white", "#ffffff"], ["black", "#000000"], ["red", "#ff0000"], ["blue", "#0000ff"]])
const ACCENT_COLOR = /^#[0-9a-fA-F]{3}(?:[0-9a-fA-F]{3})?$/
// The template's decorative rules set content:"" and nothing else.
const EMPTY_CONTENT = new RegExp(`^${PY_SPACE}*:${PY_SPACE}*(?:""|'')${PY_SPACE}*(?=[;}])`, "u")
const ASPECT_RATIO = new RegExp(`^16${PY_SPACE}*/${PY_SPACE}*9$`, "iu")

// deck_html.py compares every deck stylesheet with the one in
// apps/api/app/resources/deck_template.html. The browser bundle cannot read
// that file, so this is a copy; deck-validator-corpus.test.ts keeps it equal.
export const DECK_TEMPLATE_CSS = `
:root{--deck-accent:#0b3d91; --deck-font-sans:"Inter",system-ui,sans-serif; --deck-font-serif:Georgia,serif; --deck-size-sm:16px; --deck-size-md:20px; --deck-size-lg:28px; --deck-weight-regular:400; --deck-weight-bold:700}
*{box-sizing:border-box;margin:0;padding:0}
body{background:#e4e7ec;color:#1f2633;font-family:var(--deck-font-sans);-webkit-font-smoothing:antialiased}
main[data-deck]{display:flex;flex-direction:column;align-items:center;gap:32px;padding:40px 16px}
section[data-slide]{position:relative;flex-shrink:0;width:960px;aspect-ratio:16/9;overflow:auto;display:flex;flex-direction:column;gap:28px;padding:64px 80px 96px;background:#ffffff;box-shadow:0 1px 3px rgba(16,24,40,.14)}
section[data-slide]::before{content:"";position:absolute;left:80px;right:80px;bottom:30px;padding-top:12px;border-top:1px solid #d9dee7;font-size:13px;letter-spacing:.02em;color:#6a7385}
h1{font-size:52px;font-weight:var(--deck-weight-bold);line-height:1.1;letter-spacing:-.01em}
h2{font-size:var(--deck-size-lg);font-weight:var(--deck-weight-bold);line-height:1.2;color:#14213d}
h2::before{content:"";display:block;width:48px;height:4px;margin-bottom:16px;background:var(--deck-accent)}
h3{font-size:var(--deck-size-md);font-weight:var(--deck-weight-bold);line-height:1.3;color:var(--deck-accent);margin-bottom:14px}
p{font-size:var(--deck-size-md);line-height:1.45}
ul{list-style:none;display:flex;flex-direction:column;gap:14px}
li{position:relative;padding-left:26px;font-size:var(--deck-size-md);line-height:1.4}
li::before{content:"";position:absolute;left:0;top:.5em;width:8px;height:8px;background:var(--deck-accent)}
strong{font-weight:var(--deck-weight-bold)}
a{color:var(--deck-accent)}
aside[data-notes]{display:none}
section[data-layout="title"]{justify-content:safe center;gap:18px;background:var(--deck-accent);color:#ffffff}
section[data-layout="title"]::before{border-top-color:rgba(255,255,255,.3);color:rgba(255,255,255,.75)}
section[data-layout="title"] h2,section[data-layout="title"] h3,section[data-layout="title"] a,section[data-layout="title"] th{color:#ffffff}
section[data-layout="title"] p{font-size:var(--deck-size-lg);font-weight:var(--deck-weight-regular);color:rgba(255,255,255,.92)}
section[data-layout="title"] p + p{font-size:var(--deck-size-sm);letter-spacing:.02em;color:rgba(255,255,255,.75)}
table{width:100%;border-collapse:collapse;font-size:var(--deck-size-md);font-variant-numeric:tabular-nums}
th{padding:0 12px 10px;border-bottom:2px solid var(--deck-accent);font-size:var(--deck-size-sm);font-weight:var(--deck-weight-bold);text-align:left;color:#4a5466}
td{padding:11px 12px;border-bottom:1px solid #d9dee7}
th:first-child,td:first-child{padding-left:0}
th:nth-child(n+2),td:nth-child(n+2){text-align:right}
section[data-layout="table"] p{font-size:var(--deck-size-sm);color:#5b6475}
section[data-layout="two-column"]{display:grid;grid-template-columns:1fr 1fr;grid-template-rows:auto 1fr;column-gap:56px;row-gap:28px;align-content:start}
section[data-layout="two-column"] h2{grid-column:1 / -1}
section[data-layout="two-column"] li{font-size:var(--deck-size-md)}
`

type Declarations = Array<[string, string]>
type CssRule = { selector: string; declarations: Declarations }
// The stylesheet as deck_html.py reads it: clean keeps strings and replaces
// comments with spaces; mask also blanks strings and marks identifier
// characters x. Both keep the offsets of the source.
type CssScan = { clean: string; mask: string; names: Array<{ start: number; end: number; name: string }> }

function isNameCharacter(character: string): boolean {
  return /[A-Za-z0-9_-]/.test(character) || character.charCodeAt(0) >= 0x80
}

function endsWithFunction(name: string): boolean {
  return CSS_FUNCTIONS.some((suffix) => name.endsWith(suffix))
}

function skipComments(css: string, start: number): number {
  let index = start
  while (css.startsWith("/*", index)) {
    const end = css.indexOf("*/", index + 2)
    if (end < 0) refuse("unsafe_css")
    index = end + 2
  }
  return index
}

// A CSS escape at start: its decoded text and the index after it.
function readEscape(css: string, start: number, inString: boolean): [string, number] {
  let index = start + 1
  if (!inString) index = skipComments(css, index)
  if (index === css.length) refuse("unsafe_css")
  if (css[index] === "\n" || css[index] === "\f") {
    if (!inString) refuse("unsafe_css")
    return ["", index + 1]
  }
  let digits = ""
  while (index < css.length && digits.length < 6 && HEX_DIGIT.test(css[index])) {
    digits += css[index]
    index += 1
    if (!inString) index = skipComments(css, index)
  }
  if (!digits) {
    const character = String.fromCodePoint(css.codePointAt(index)!)
    return [character, index + character.length]
  }
  const codePoint = Number.parseInt(digits, 16)
  if (index < css.length && " \t\n\f".includes(css[index])) index += 1
  const valid = codePoint > 0 && codePoint <= 0x10ffff && (codePoint < 0xd800 || codePoint > 0xdfff)
  return [valid ? String.fromCodePoint(codePoint) : "�", index]
}

/**
 * One linear pass. An unterminated comment or string, a raw newline in a
 * string, a refused function or at-rule refuses at once; generated text
 * (content, counters, attr()) refuses after the whole pass.
 */
function scanCss(css: string, allowEmptyContent = false): CssScan {
  if (css.includes("<")) refuse("unsafe_css")
  let clean = ""
  let mask = ""
  const names: CssScan["names"] = []
  let index = 0
  let name = ""
  let marker = ""
  let textRule: string | null = null
  while (index < css.length) {
    const start = index
    const character = css[index]
    if (css.startsWith("/*", index)) {
      index = skipComments(css, index)
      clean += " ".repeat(index - start)
      mask += " ".repeat(index - start)
      continue
    }
    if (character === '"' || character === "'") {
      index += 1
      while (index < css.length && css[index] !== character) {
        if (css[index] === "\n" || css[index] === "\f") refuse("unsafe_css")
        index = css[index] === "\\" ? readEscape(css, index, true)[1] : index + 1
      }
      if (index === css.length) refuse("unsafe_css")
      index += 1
      clean += css.slice(start, index)
      mask += " ".repeat(index - start)
      name = ""
      marker = ""
      continue
    }
    if (isNameCharacter(character) || character === "\\") {
      let decoded = ""
      let raw = ""
      let pieceStart = index
      while (index < css.length) {
        if (css.startsWith("/*", index)) {
          // A comment joins the identifier for the refusals and stays a space in clean.
          raw += css.slice(pieceStart, index)
          const commentStart = index
          index = skipComments(css, index)
          raw += " ".repeat(index - commentStart)
          pieceStart = index
        } else if (css[index] === "\\") {
          const [value, after] = readEscape(css, index, false)
          decoded += value
          index = after
        } else if (isNameCharacter(css[index])) {
          decoded += css[index]
          index += 1
        } else {
          break
        }
      }
      name = decoded.toLowerCase()
      if (textRule === null && name === "content" && !(allowEmptyContent && css.slice(start, index) === "content" && EMPTY_CONTENT.test(css.slice(index)))) {
        textRule = "css_content"
      }
      if (textRule === null && COUNTER_PROPERTIES.has(name)) textRule = "css_counter"
      if (
        name.includes("<") ||
        name.split("(").slice(0, -1).some(endsWithFunction) ||
        name === "@import" ||
        name === "!important" ||
        (marker === "@" && name === "import") ||
        (marker === "!" && name === "important")
      ) {
        refuse("unsafe_css")
      }
      marker = ""
      clean += raw + css.slice(pieceStart, index)
      // Escaped punctuation belongs to the identifier, not the CSS grammar.
      mask += "x".repeat(index - start)
      names.push({ start, end: index, name })
      continue
    }
    if (character === "(") {
      if (textRule === null && (name === "counter" || name === "counters")) textRule = "css_counter"
      if (textRule === null && name === "attr") textRule = "css_attr"
      if (endsWithFunction(name)) refuse("unsafe_css")
    }
    if (!PY_SPACE_CHARACTER.test(character)) {
      marker = character === "@" || character === "!" ? character : ""
      name = ""
    }
    clean += character
    mask += character
    index += 1
  }
  if (textRule !== null) refuse(textRule)
  return { clean, mask, names }
}

function declarations(css: string, mask?: string): Declarations {
  if (mask === undefined) {
    const scan = scanCss(css)
    return declarations(scan.clean, scan.mask)
  }
  const result: Declarations = []
  let start = 0
  let depth = 0
  const parts = `${mask};`
  for (let index = 0; index < parts.length; index += 1) {
    const character = parts[index]
    if (character === "(") {
      depth += 1
    } else if (character === ")") {
      depth -= 1
    } else if (character === ";" && depth === 0) {
      const part = strip(css.slice(start, index))
      if (part) {
        const colon = part.indexOf(":")
        const name = colon < 0 ? "" : strip(part.slice(0, colon))
        const value = colon < 0 ? "" : strip(part.slice(colon + 1))
        if (!name || !value) refuse("css_declaration")
        result.push([name, value])
      }
      start = index + 1
    }
  }
  if (depth !== 0) refuse("css_declaration")
  return result
}

// Top-level rules in order; a rule's declarations are read as it is reached.
function cssRules({ clean, mask }: CssScan): CssRule[] {
  const rules: CssRule[] = []
  let start = 0
  let depth = 0
  let selector = ""
  let bodyStart = 0
  for (let index = 0; index < mask.length; index += 1) {
    const character = mask[index]
    if (character === "{") {
      if (depth === 0) {
        selector = strip(clean.slice(start, index))
        bodyStart = index + 1
      }
      depth += 1
    } else if (character === "}") {
      depth -= 1
      if (depth === 0) {
        rules.push({ selector, declarations: declarations(clean.slice(bodyStart, index), mask.slice(bodyStart, index)) })
        start = index + 1
      }
    } else if (character === ";" && depth === 0) {
      refuse("stylesheet_template")
    }
    if (depth < 0) refuse("css_declaration")
  }
  if (depth !== 0) refuse("css_declaration")
  if (strip(clean.slice(start))) refuse("stylesheet_template")
  return rules
}

function literalColor(value: string): string | null {
  const color = strip(value.toLowerCase())
  if (/^#[0-9a-f]{3}$/.test(color)) return `#${Array.from(color.slice(1), (digit) => digit + digit).join("")}`
  if (/^#[0-9a-f]{6}$/.test(color)) return color
  const rgb = RGB.exec(color)?.slice(1).map(Number)
  if (rgb && rgb.every((channel) => channel <= 255)) {
    return `#${rgb.map((channel) => channel.toString(16).padStart(2, "0")).join("")}`
  }
  return NAMED_COLORS.get(color) ?? null
}

// Styles that hide text, generate none of it, or move it off the slide.
function checkTextCss(found: Declarations, notes: boolean): void {
  const values = new Map(found.map(([name, value]) => [name.toLowerCase(), value.toLowerCase()]))
  for (const [property, entry] of found) {
    const name = property.toLowerCase()
    const value = entry.toLowerCase()
    if (name === "display" && value === "none" && !notes) refuse("css_display_none")
    if (name === "visibility" && (value === "hidden" || value === "collapse")) refuse("css_visibility_hidden")
    if (SIZE_PROPERTIES.has(name) && ZERO_SIZE.test(value)) {
      refuse(name === "font-size" ? "css_font_size_zero" : "css_zero_size")
    }
    if (OFF_CANVAS_PROPERTIES.has(name)) refuse("css_off_canvas")
  }
  const foreground = values.get("color") ?? ""
  const background = values.get("background-color") ?? values.get("background") ?? ""
  const color = literalColor(foreground)
  const equalLiteral = foreground === background && LITERAL_VALUE.test(foreground) && !CSS_WIDE_KEYWORDS.has(foreground)
  if ((color !== null && color === literalColor(background)) || equalLiteral) refuse("css_same_color")
}

let templateRules: CssRule[] | null = null

function sameRule(one: CssRule, other: CssRule): boolean {
  return one.selector === other.selector && one.declarations.length === other.declarations.length &&
    one.declarations.every(([name, value], index) => name === other.declarations[index][0] && value === other.declarations[index][1])
}

function readTemplateRules(): CssRule[] {
  if (templateRules === null) templateRules = cssRules(scanCss(DECK_TEMPLATE_CSS, true))
  return templateRules
}

// The template's rules in order, each with the template's declarations;
// only the :root --deck-accent value may differ, as a #rgb or #rrggbb color.
function compareTemplate(rules: CssRule[]): void {
  const template = readTemplateRules()
  if (rules.length !== template.length) refuse("stylesheet_template")
  rules.forEach(({ selector, declarations: found }, index) => {
    const expected = template[index]
    if (selector !== expected.selector || found.length !== expected.declarations.length) refuse("stylesheet_template")
    found.forEach(([name, value], position) => {
      const [expectedName, expectedValue] = expected.declarations[position]
      if (name !== expectedName) refuse("stylesheet_template")
      if (selector === ":root" && name === "--deck-accent") {
        // literalColor still reads rgb() and named colors in other declarations.
        if (!ACCENT_COLOR.test(value)) refuse("color_token")
        const color = literalColor(value)
        if (color === null) refuse("color_token")
        // WCAG AA: the accent is text on white slides and the background
        // behind white text on title slides, so it needs 4.5:1 against white.
        const linear = [1, 3, 5].map((index) => {
          const channel = parseInt(color.slice(index, index + 2), 16) / 255
          return channel <= 0.04045 ? channel / 12.92 : ((channel + 0.055) / 1.055) ** 2.4
        })
        const luminance = linear[0] * 0.2126 + linear[1] * 0.7152 + linear[2] * 0.0722
        if (1.05 / (luminance + 0.05) < 4.5) refuse("css_same_color")
      } else if (value !== expectedValue) {
        refuse("stylesheet_template")
      }
    })
  })
}

// The checked stylesheet with :root rewritten to :host, and its deck tokens:
// custom properties declared in any top-level rule whose selector list holds :root.
function readStylesheet(css: string): { css: string; tokens: Map<string, string> } {
  const scan = scanCss(css, true)
  const rules = cssRules(scan)
  const template = readTemplateRules()
  for (const { selector, declarations: found } of rules) {
    // Only the template's own decorative rules may create empty boxes.
    if (selector.includes("::") && template.some((rule) => sameRule(rule, { selector, declarations: found }))) continue
    if (found.some(([name]) => name === "content")) refuse("css_content")
    checkTextCss(found, selector === "aside[data-notes]")
  }
  const tokens = new Map<string, string>()
  let aspectRatio = false
  let hiddenNotes = false
  for (const { selector, declarations: found } of rules) {
    const selectors = new Set(selector.split(",").map(strip))
    if (!selectors.has(":root") && !selectors.has("section[data-slide]") && !selectors.has("aside[data-notes]")) continue
    const values = new Map(found)
    if (selectors.has(":root")) {
      for (const [name, value] of values) {
        if (!name.startsWith("--")) continue
        if (!TOKEN_PATTERN.test(name)) refuse("root_tokens")
        tokens.set(name, value)
      }
    }
    const aspect = values.get("aspect-ratio")
    if (selectors.has("section[data-slide]") && aspect !== undefined) aspectRatio = ASPECT_RATIO.test(aspect)
    const display = values.get("display")
    if (selectors.has("aside[data-notes]") && display !== undefined) hiddenNotes = display.toLowerCase() === "none"
  }
  if (tokens.size === 0) refuse("root_tokens")
  if (!aspectRatio) refuse("slide_aspect_ratio")
  if (!hiddenNotes) refuse("notes_visibility")
  compareTemplate(rules)
  let rewritten = ""
  let copied = 0
  for (const { start, end, name } of scan.names) {
    if (name !== "root" || scan.mask[start - 1] !== ":") continue
    rewritten += `${css.slice(copied, start - 1)}:host`
    copied = end
  }
  return { css: rewritten + css.slice(copied), tokens }
}

// ---- Source ---------------------------------------------------------------
// The shared source pass (html-contract/source-scan.ts) with the deck's source
// guard. The scanner models only libxml2's paragraph closers: for a non-deck
// tag inside a text element, strong or div, the browser may give a different
// refusal code than the server. Both refuse.

// deck_html.py's _check_attributes: the element, then each attribute in
// source order, then the link and charset values.
function attributeRule(tag: string, names: readonly string[], value: (name: string) => string | null): string | null {
  if (FORBIDDEN_TAGS.has(tag) || (tag === "meta" && !names.includes("charset"))) return "forbidden_element"
  if (!ALLOWED_TAGS.has(tag)) return "forbidden_element"
  if (WRAPPER_TAGS.has(tag) && names.includes("data-id")) return "structural_id"
  const allowed = ATTRIBUTES.get(tag)
  for (const name of names) {
    if (name.startsWith("on")) return "event_attribute"
    if (name === "src" || name === "srcset") return "external_source"
    if (name === "style" && !TEXT_TAGS.has(tag)) return "style_on_non_text"
    if (name !== "class" && !allowed?.has(name)) return "forbidden_attribute"
  }
  if (tag === "a" && !HREF_PATTERN.test(value("href") ?? "")) return "link_href"
  if (tag === "meta" && (value("charset") ?? "").toLowerCase() !== "utf-8") return "charset"
  return null
}

const DECK_SCAN: ScanPolicy = {
  selfCloses: () => false,
  // The source guard: a link inside a link, a forbidden element, the element's
  // attributes, then a repeated attribute.
  guard: ({ name, names, value, count }, tags) =>
    name === "a" && tags.open.includes("a") ? "nested_anchor"
      : FORBIDDEN_TAGS.has(name) ? "forbidden_element"
        : attributeRule(name, names, value) ?? (names.length !== count ? "duplicate_attribute" : null),
  read: ({ name, names }, tags) => {
    if (TABLE_PARTS.has(name) && tags.openTables === 0) return attributeRule(name, names, () => null) ?? "content_model"
    // The browser moves an element written directly in a table before the table.
    if (TABLE_CONTEXT.has(tags.open.at(-1) ?? "") && !TABLE_PARTS.has(name)) {
      return attributeRule(name, names, () => null) ?? (INLINE_TAGS.has(name) ? "element_placement" : "content_model")
    }
    if ((CLOSES_PARAGRAPH.has(name) || BROWSER_CLOSES_PARAGRAPH.has(name)) && !TABLE_PARTS.has(name) && tags.open.includes("p")) {
      return name === "main" ? "deck_root" : name === "section" ? "inline_markup" : "content_model"
    }
    return null
  },
  opens: ({ name }) => name !== "br" && name !== "meta",
}

// The parsed tree must hold exactly the elements and data-ids the source wrote.
// The parser may add html, head and body, and a tbody around a table's rows.
function refuseRepairs(parsed: Document, tags: SourceTags): void {
  const parsedCounts = new Map<string, number>()
  for (const element of parsed.getElementsByTagName("*")) {
    parsedCounts.set(element.localName, (parsedCounts.get(element.localName) ?? 0) + 1)
  }
  for (const name of new Set([...tags.counts.keys(), ...parsedCounts.keys()])) {
    const written = tags.counts.get(name) ?? 0
    const read = parsedCounts.get(name) ?? 0
    const repaired = IMPLIED_TAGS.has(name) ? written > 1 : name === "tbody" ? read < written : read !== written
    if (repaired) refuse("source_repaired")
  }
  const parsedIds = Array.from(parsed.querySelectorAll("[data-id]"), (element) => element.getAttribute("data-id")).sort()
  const writtenIds = [...tags.ids].sort()
  if (parsedIds.length !== writtenIds.length || parsedIds.some((id, index) => id !== writtenIds[index])) refuse("source_repaired")
}

// ---- HTML -----------------------------------------------------------------

function claimId(element: Element, seen: Set<string>): void {
  const id = element.getAttribute("data-id")
  if (id === null) refuse("missing_id")
  if (!ID_PATTERN.test(id)) refuse("invalid_id")
  if (seen.has(id)) refuse("duplicate_id")
  seen.add(id)
}

// A text element's style attribute as property → token: only font-family,
// font-size and font-weight, each var(--deck-…), and with tokens, a declared one.
function fontStyle(style: string, tokens: ReadonlyMap<string, string> | null): Map<string, string> {
  let found: Declarations
  try {
    found = declarations(style)
  } catch (error) {
    if (!(error instanceof ContractRefusal)) throw error
    refuse(TEXT_CSS_RULES.has(error.rule) ? error.rule : "font_style")
  }
  checkTextCss(found, false)
  const fonts = new Map<string, string>()
  for (const [name, value] of found) {
    const token = FONT_VALUE.exec(value)?.[1]
    const prefix = FONT_TOKEN_PREFIXES.get(name)
    if (prefix === undefined || !token) refuse("font_style")
    if (tokens && !tokens.has(token)) refuse("undeclared_token")
    if (!token.startsWith(prefix)) refuse("font_style")
    fonts.set(name, token)
  }
  return fonts
}

/** The font tokens a valid deck element's style sets, by property. */
export function readFontStyle(element: Element): Map<string, string> {
  const style = element.getAttribute("style")
  if (style === null) return new Map()
  try {
    return fontStyle(style, null)
  } catch (error) {
    if (error instanceof ContractRefusal) return new Map()
    throw error
  }
}

const TEXT_SELECTOR = [...TEXT_TAGS].join(", ")

// Text written directly in the element, not in a child element.
function holdsText(element: Element): boolean {
  return Array.from(element.childNodes).some((child) => child.nodeType === TEXT_NODE && strip((child as Text).data) !== "")
}

// deck_html.py's element checks, element by element in document order.
function checkElements(root: Element, main: Element, tokens: ReadonlyMap<string, string>): void {
  const seen = new Set<string>()
  for (const element of [root, ...Array.from(root.querySelectorAll("*"))]) {
    const tag = element.localName
    const parent = element.parentElement
    const inText = parent?.closest(TEXT_SELECTOR) != null
    if (FORBIDDEN_TAGS.has(tag)) refuse("forbidden_element")
    if (inText && (TEXT_TAGS.has(tag) || WRAPPER_TAGS.has(tag))) refuse("content_model")
    if (inText && !INLINE_TAGS.has(tag)) refuse("inline_markup")
    if (tag === "a" && parent?.closest("a")) refuse("nested_anchor")
    const rule = attributeRule(tag, element.getAttributeNames(), (name) => element.getAttribute(name))
    if (rule !== null) refuse(rule)
    if (tag === "section" && parent !== main) refuse("slide_structure")
    if ((TEXT_TAGS.has(tag) || WRAPPER_TAGS.has(tag)) && !parent?.closest("section")) refuse("element_placement")
    if (INLINE_TAGS.has(tag) && !inText) refuse("element_placement")
    const children = parent ? CHILD_TAGS.get(parent.localName) : undefined
    if (children && !children.has(tag)) refuse("content_model")
    // A browser draws thead first wherever it is written, so the text order would differ.
    if (tag === "table" && Array.from(element.children).slice(1).some((child) => child.localName === "thead")) {
      refuse("content_model")
    }
    if (TEXT_TAGS.has(tag) || tag === "section") claimId(element, seen)
    if (tag === "section") {
      const layout = element.getAttribute("data-layout")
      if (layout !== null && !LAYOUTS.has(layout)) refuse("slide_layout")
      if (element.getElementsByTagName("aside").length > 1) refuse("notes_count")
    }
    if (tag === "aside" && !element.hasAttribute("data-notes")) refuse("notes_marker")
    const style = element.getAttribute("style")
    if (style !== null) fontStyle(style, tokens)
    if (!TEXT_TAGS.has(tag) && !INLINE_TAGS.has(tag) && tag !== "title" && tag !== "style" && holdsText(element)) {
      refuse("element_placement")
    }
  }
}

// ---- Canonical file -------------------------------------------------------
// deck_html.py stores a deck as libxml2's HTML writer prints the parsed tree,
// and the size limit applies to those UTF-8 bytes. The browser's tree differs
// from libxml2's where the source scan keeps what it wrote: attributes written
// without a value, the tbody a browser adds around a table's rows, and the
// whitespace after <html> and after </body>.

/** Per parsed element: attributes written without a value, and a tbody the source never wrote. */
export type DeckMarks = { bare: WeakMap<Element, ReadonlySet<string>>; addedTbody: WeakSet<Element> }

const VOID_TAGS = new Set(["br", "meta"])

// Pairs each parsed element with the start tag that wrote it, in document
// order; the parser may add only html, head, body and tbody.
function markSource(parsed: Document, tags: SourceTags): DeckMarks {
  const marks: DeckMarks = { bare: new WeakMap(), addedTbody: new WeakSet() }
  let next = 0
  for (const element of parsed.getElementsByTagName("*")) {
    const written = tags.starts[next]
    if (written?.name === element.localName) {
      if (written.bare.size > 0) marks.bare.set(element, written.bare)
      next += 1
    } else if (element.localName === "tbody") {
      marks.addedTbody.add(element)
    } else if (!IMPLIED_TAGS.has(element.localName)) {
      refuse("source_repaired")
    }
  }
  if (next !== tags.starts.length) refuse("source_repaired")
  return marks
}

/** Marks for a deep copy, added to into: each copied element keeps its original's. */
export function copyDeckMarks(
  original: Element,
  copy: Element,
  marks: DeckMarks,
  copied: DeckMarks = { bare: new WeakMap(), addedTbody: new WeakSet() },
): DeckMarks {
  const copies = [copy, ...Array.from(copy.querySelectorAll("*"))]
  ;[original, ...Array.from(original.querySelectorAll("*"))].forEach((element, index) => {
    const bare = marks.bare.get(element)
    if (bare) copied.bare.set(copies[index], bare)
    if (marks.addedTbody.has(element)) copied.addedTbody.add(copies[index])
  })
  return copied
}

function startTag(element: Element, marks: DeckMarks): string {
  const bare = marks.bare.get(element)
  let html = `<${element.localName}`
  for (const { name, value } of Array.from(element.attributes)) html += attributeHtml(name, value, bare?.has(name) ?? false)
  return `${html}>`
}

// trimmed: a text node written with less text than the tree holds.
function writeNode(node: Node, marks: DeckMarks, trimmed: { node: Node; data: string } | null): string {
  if (node.nodeType === TEXT_NODE) {
    const data = node === trimmed?.node ? trimmed.data : (node as Text).data
    return node.parentElement?.localName === "style" ? data : escapeText(data)
  }
  if (node.nodeType === COMMENT_NODE) return `<!--${(node as Comment).data}-->`
  if (node.nodeType !== ELEMENT_NODE) return ""
  const element = node as Element
  const inner = Array.from(element.childNodes, (child) => writeNode(child, marks, trimmed)).join("")
  if (marks.addedTbody.has(element)) return inner
  if (VOID_TAGS.has(element.localName)) return startTag(element, marks)
  return `${startTag(element, marks)}${inner}</${element.localName}>`
}

/** An element of a parsed deck as deck_html.py writes it. */
export function writeDeckElement(element: Element, marks: DeckMarks): string {
  return writeNode(element, marks, null)
}

function writeDeck(
  source: string,
  tags: SourceTags,
  marks: DeckMarks,
  [root, head, body, main]: [HTMLElement, Element, HTMLElement, Element],
): { html: string; main: [number, number] } {
  const frame = documentFrame(source, tags)
  const afterHtmlTag = writeFrame(frame.afterHtmlTag)
  const afterBody = writeFrame(frame.afterBody)
  const moved = frame.moved.reduce((length, item) => length + (item.type === "text" ? item.data.length : 0), 0)
  let last: Node = body
  while (last.lastChild) last = last.lastChild
  const trimmed = moved > 0 && last.nodeType === TEXT_NODE ? { node: last, data: (last as Text).data.slice(0, -moved) } : null
  const nodes = Array.from(root.childNodes)
  let html = `<!DOCTYPE html>\n${startTag(root, marks)}${afterHtmlTag}`
  for (const node of nodes.slice(nodes.indexOf(head), nodes.indexOf(body))) html += writeNode(node, marks, trimmed)
  html += startTag(body, marks)
  let range: [number, number] = [0, 0]
  for (const node of Array.from(body.childNodes)) {
    const start = html.length
    html += writeNode(node, marks, trimmed)
    if (node === main) range = [start, html.length]
  }
  return { html: `${html}</body>${afterBody}</html>`, main: range }
}

// ---- Text -----------------------------------------------------------------

const MARKDOWN_ELEMENTS = "h1, h2, h3, p, li, td, th, figcaption, aside"
const HEADINGS = new Set(["h1", "h2", "h3"])

function tableMarkdown(rows: string[][]): string {
  const lines = rows.map((cells) => `| ${cells.join(" | ")} |`)
  lines.splice(1, 0, `| ${rows[0].map(() => "---").join(" | ")} |`)
  return lines.join("\n")
}

function slideMarkdown(slide: Element, number: number): string {
  const elements = Array.from(slide.querySelectorAll(MARKDOWN_ELEMENTS))
  const title = elements.find((element) => HEADINGS.has(element.localName))
  const blocks: Array<string | string[][]> = [
    `## Slide ${number}${title ? `: ${flattenDeckText(title).replaceAll("\n", " ")}` : ""}`,
  ]
  // The table or list the last block belongs to.
  let group: Element | null = null
  let row: Element | null = null
  let listNumber = 0
  let notes: string | null = null
  for (const element of elements) {
    if (element === title) continue
    const tag = element.localName
    const text = flattenDeckText(element)
    const parent = element.parentElement!
    if (tag === "aside") {
      notes = text
    } else if (tag === "td" || tag === "th") {
      const table = element.closest("table") ?? parent
      if (table !== group) {
        blocks.push([])
        group = table
      }
      const rows = blocks.at(-1) as string[][]
      if (parent !== row) {
        rows.push([])
        row = parent
      }
      rows.at(-1)!.push(text.replaceAll("\\", "\\\\").replaceAll("|", "\\|").replaceAll("\n", " "))
    } else if (tag === "li") {
      listNumber = group === parent ? listNumber + 1 : 1
      const prefix = parent.localName === "ol" ? `${listNumber}. ` : "- "
      const item = prefix + text.replaceAll("\n", `\n${" ".repeat(prefix.length)}`)
      if (group === parent) {
        blocks.push(`${blocks.pop() as string}\n${item}`)
      } else {
        blocks.push(item)
        group = parent
      }
    } else {
      blocks.push(HEADINGS.has(tag) ? `### ${text.replaceAll("\n", " ")}` : text)
      group = null
    }
  }
  const lines = blocks.map((block) => (typeof block === "string" ? block : tableMarkdown(block)))
  if (notes !== null) lines.push(`Notes: ${notes}`)
  return lines.join("\n\n")
}

/** The deck's text in Markdown, as deck_html.py renders deck_text_v1. */
export function deckMarkdown(deck: SanitizedDeck): string {
  const main = deck.body.querySelector("main[data-deck]")!
  return Array.from(main.children, (slide, index) => slideMarkdown(slide, deck.slides[index].number)).join("\n\n")
}

// ---- Deck -----------------------------------------------------------------

// deck_html.py's parse_deck: the source's encoding and controls, libxml2's
// strict parse, the tree's controls, _validate_deck, then the source guard.
function validateDeck(source: string): SanitizedDeck {
  if (LONE_SURROGATE.test(source)) refuse("utf8")
  checkControls(source)
  const tags = scanSource(source, decodeAttribute, DECK_SCAN)
  if (tags.early !== null) refuse(tags.early)
  // deck_html.py reads the source guard again when the parse fails.
  if (tags.parseFailure) refuse(tags.guard ?? "html_input")
  const parsed = new DOMParser().parseFromString(source, "text/html")
  checkTreeControls(parsed)
  if (tags.moved !== null) refuse(tags.moved)
  refuseRepairs(parsed, tags)
  const marks = markSource(parsed, tags)
  const root = parsed.documentElement
  if (tags.afterHtml) refuse("document_siblings")
  const mains = root.getElementsByTagName("main")
  if (mains.length !== 1 || !mains[0].hasAttribute("data-deck")) refuse("deck_root")
  const main = mains[0]
  const sections = Array.from(main.children)
  if (sections.length === 0) refuse("slide_structure")
  sections.forEach((section, index) => {
    if (section.localName !== "section") refuse("content_model")
    if (!section.hasAttribute("data-slide")) refuse("slide_structure")
    if (section.getAttribute("data-slide") !== String(index + 1)) refuse("slide_sequence")
  })
  const styles = root.getElementsByTagName("style")
  if (styles.length !== 1) refuse("style_count")
  const { css, tokens } = readStylesheet(styles[0].textContent ?? "")
  checkElements(root, main, tokens)
  // The browser always supplies a head and keeps html's children to head and
  // body; libxml2 supplies a head only for head content, and places content
  // written after </body> beside them.
  if (!tags.head || tags.htmlChild) refuse("document_structure")
  const head = parsed.head
  const body = parsed.body
  if (body.children.length !== 1 || body.children[0] !== main) refuse("deck_root")
  if (Array.from(head.children, (element) => element.localName).sort().join() !== "meta,style,title") refuse("head_structure")
  if (["meta", "title", "style"].some((tag) => Array.from(root.getElementsByTagName(tag)).some((element) => element.parentElement !== head))) {
    refuse("head_structure")
  }
  if ((root.getAttribute("data-deck-version") ?? "1") !== "1") refuse("deck_version")
  const canonical = writeDeck(source, tags, marks, [root, head, body, main])
  if (new TextEncoder().encode(canonical.html).length > MAX_BYTES) refuse("file_size")
  if (tags.guard !== null) refuse(tags.guard)
  const slides = sections.map((section, index): DeckSlide => {
    const aside = section.getElementsByTagName("aside")[0]
    const notes = aside ? flattenDeckText(aside) : ""
    return { number: index + 1, notes: notes.trim() ? notes : null }
  })
  return { css, body, slides, tokens, canonical: canonical.html, canonicalMain: canonical.main, marks }
}

/**
 * Validates a deck file; the rule names the first violation. It parses with
 * the browser's DOMParser, so a server render must keep the deck client-only.
 */
export function readDeck(html: string): DeckReading {
  if (typeof DOMParser === "undefined") {
    throw new Error("readDeck needs the browser DOMParser: render a deck on the client only")
  }
  try {
    return { deck: validateDeck(html), rule: null }
  } catch (error) {
    if (error instanceof ContractRefusal) return { deck: null, rule: error.rule }
    throw error
  }
}

export function sanitizeDeck(html: string): SanitizedDeck | null {
  return readDeck(html).deck
}
