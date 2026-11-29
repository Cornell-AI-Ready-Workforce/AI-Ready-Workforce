// The character layer that deck_html_v1 and output_html_v1 share on the server
// (deck_html.py's _check_controls, _source_bytes and _normalize_tree_controls):
// the browser mirrors refuse what it refuses, with the same rule.

/** A contract refusal; rule is the server validator's rule name. */
export class ContractRefusal extends Error {
  constructor(readonly rule: string) {
    super(`html contract refused: ${rule}`)
  }
}

export function refuse(rule: string): never {
  throw new ContractRefusal(rule)
}

export const ID_PATTERN = /^[a-z0-9][a-z0-9-]{0,63}$/
// ASCII-only, as the server's scheme check is: without the u flag, /i never
// matches a non-ASCII letter, such as U+0131 or U+017F, to an ASCII one.
export const HREF_PATTERN = /^(?:https?|mailto):/i
// Python's whitespace: str.isspace(), str.strip() and \s on the server.
export const PY_SPACE = "[\\t\\n\\v\\f\\r\\x1c-\\x1f \\x85\\xa0\\u1680\\u2000-\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000]"
export const PY_SPACE_CHARACTER = new RegExp(`^${PY_SPACE}$`, "u")
const PY_STRIP = new RegExp(`^${PY_SPACE}+|${PY_SPACE}+$`, "gu")

/** Python's str.strip(). */
export function strip(text: string): string {
  return text.replace(PY_STRIP, "")
}

// The server refuses control, format and private-use characters, every
// Default_Ignorable_Code_Point and the noncharacters, except tab, line feed,
// ZWNJ and ZWJ. U+FE0E and U+FE0F pass directly after a character that is not
// one of them, so a typed emoji keeps its presentation selector. Unassigned
// code points pass: the server's Unicode 16.0.0 and the browser's own Unicode
// version disagree on which those are.
// deck_html_rules.py's DEFAULT_IGNORABLE_CODE_POINT_RANGES, Unicode 16.0.0
// DerivedCoreProperties.txt.
const DEFAULT_IGNORABLE_CODE_POINT_RANGES: ReadonlyArray<readonly [number, number]> = [
  [0x00ad, 0x00ad], [0x034f, 0x034f], [0x061c, 0x061c], [0x115f, 0x1160], [0x17b4, 0x17b5],
  [0x180b, 0x180f], [0x200b, 0x200f], [0x202a, 0x202e], [0x2060, 0x206f], [0x3164, 0x3164],
  [0xfe00, 0xfe0f], [0xfeff, 0xfeff], [0xffa0, 0xffa0], [0xfff0, 0xfff8], [0x1bca0, 0x1bca3],
  [0x1d173, 0x1d17a], [0xe0000, 0xe0fff],
]
const codePointClass = (codepoint: number) => `\\u{${codepoint.toString(16)}}`
const IGNORABLE = DEFAULT_IGNORABLE_CODE_POINT_RANGES.map(([start, end]) => `${codePointClass(start)}-${codePointClass(end)}`).join("")
const NONCHARACTERS = Array.from({ length: 17 }, (_, plane) => `\\u{${plane.toString(16)}fffe}\\u{${plane.toString(16)}ffff}`).join("")
const SELECTOR = "\\u{fe0e}\\u{fe0f}"
const CONTROL_CHARACTER = new RegExp(
  `^[${SELECTOR}]|[${SELECTOR}][${SELECTOR}]|(?![\\t\\n\\u200c\\u200d${SELECTOR}])[\\p{Cc}\\p{Cf}\\p{Co}${IGNORABLE}\\u{fdd0}-\\u{fdef}${NONCHARACTERS}]`,
  "u",
)
// The server's numeric and named character references; the u flag folds
// case as Python's re.I does.
const CHARACTER_REFERENCE = /&#(?:x[0-9a-f]+|[0-9]+);?|&[a-z][a-z0-9]+;?/giu
// A UTF-16 surrogate without its pair has no UTF-8 encoding.
export const LONE_SURROGATE = /[\uD800-\uDFFF]/u

/** The text holds a character the server refuses as control_character. */
export function hasControlCharacter(text: string): boolean {
  return CONTROL_CHARACTER.test(text)
}

// html.unescape's value for each named reference: the browser decodes a
// reference in text as Python does, the longest legacy name included.
function decodeNamedReferences(spellings: ReadonlySet<string>): Map<string, string> {
  const ordered = [...spellings]
  // U+E000 ends each spelling; no named reference decodes to it.
  const body = new DOMParser().parseFromString(`<!DOCTYPE html><body>${ordered.join("")}`, "text/html").body
  const values = (body.textContent ?? "").split("")
  return new Map(ordered.map((spelling, index) => [spelling, values[index] ?? spelling]))
}

// The server checks the source before it parses (U+000D included), then the
// source with its character references decoded, so a reference after an
// emoji reads as that emoji's selector.
export function checkControls(source: string): void {
  if (CONTROL_CHARACTER.test(source)) refuse("control_character")
  const references = [...source.matchAll(CHARACTER_REFERENCE)].map(([spelling]) => spelling)
  if (references.length === 0) return
  const named = decodeNamedReferences(new Set(references.filter((spelling) => spelling[1] !== "#")))
  const decoded = source.replace(CHARACTER_REFERENCE, (spelling) => {
    if (spelling[1] !== "#") return named.get(spelling) ?? spelling
    const digits = spelling.slice(2).replace(/;$/, "")
    const hexadecimal = digits[0] === "x" || digits[0] === "X"
    const value = (hexadecimal ? digits.slice(1) : digits).replace(/^0+/, "") || "0"
    if (value.length > (hexadecimal ? 6 : 7)) return spelling
    const codepoint = parseInt(value, hexadecimal ? 16 : 10)
    return codepoint <= 0x10ffff ? String.fromCodePoint(codepoint) : spelling
  })
  if (CONTROL_CHARACTER.test(decoded)) refuse("control_character")
}

// The server's tree check: each text, comment and attribute value inside
// <html> on its own, so a selector cannot start one.
// exempt: the data of comments the mirror wrote itself, which the source never held.
export function checkTreeControls(parsed: Document, exempt?: string): void {
  const walker = parsed.createTreeWalker(parsed.documentElement, NodeFilter.SHOW_TEXT | NodeFilter.SHOW_COMMENT)
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    const data = (node as CharacterData).data
    if (!(node.nodeType === Node.COMMENT_NODE && data === exempt) && CONTROL_CHARACTER.test(data)) refuse("control_character")
  }
  for (const element of Array.from(parsed.getElementsByTagName("*"))) {
    for (const { value } of Array.from(element.attributes)) {
      if (CONTROL_CHARACTER.test(value)) refuse("control_character")
    }
  }
}

// Text with its character references decoded as the HTML parser decodes text.
export function decodeText(text: string): string {
  return new DOMParser().parseFromString(`<!DOCTYPE html><body>${text}`, "text/html").body.textContent ?? text
}

/** Texts without "<", decoded in one parse; U+E000, which a valid source cannot hold, separates them. */
export function decodeTexts(texts: readonly string[]): string[] {
  return texts.length === 0 ? [] : decodeText(texts.join("\ue000")).split("\ue000")
}

// The references every parser decodes alike: numeric ones to a printable code
// point, and the five XML entities.
const SIMPLE_REFERENCE = /&(?:#([0-9]{1,7})|#[xX]([0-9a-fA-F]{1,6})|(amp|lt|gt|quot|apos));/g
const XML_ENTITIES: Readonly<Record<string, string>> = { amp: "&", lt: "<", gt: ">", quot: '"', apos: "'" }

function decodeSimple(value: string): string | null {
  let simple = true
  const decoded = value.replace(SIMPLE_REFERENCE, (_, decimal?: string, hexadecimal?: string, name?: string) => {
    if (name) return XML_ENTITIES[name]
    const codepoint = decimal ? Number(decimal) : parseInt(hexadecimal!, 16)
    simple &&= codepoint >= 0x20 && !(codepoint >= 0x7f && codepoint <= 0x9f) && !(codepoint >= 0xd800 && codepoint <= 0xdfff) && codepoint <= 0x10ffff
    return simple ? String.fromCodePoint(codepoint) : ""
  })
  return simple && value.split("&").length - 1 === (value.match(SIMPLE_REFERENCE)?.length ?? 0) ? decoded : null
}

// html.parser's attribute values, with character references decoded.
export function decodeAttribute(value: string): string {
  if (!value.includes("&")) return value
  const simple = decodeSimple(value)
  if (simple !== null) return simple
  const parsed = new DOMParser().parseFromString(`<p title="${value.replaceAll('"', "&quot;")}">`, "text/html")
  return parsed.body.firstElementChild?.getAttribute("title") ?? value
}
