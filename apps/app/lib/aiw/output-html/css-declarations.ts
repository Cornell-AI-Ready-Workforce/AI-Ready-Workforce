// output_html_declarations.py: each declaration judged alone, in a fixed
// order: token-name rules, external and generating functions, unbounded
// values and shorthands, then css_content, css_hidden_text, css_reorder,
// css_overlay and color_literal, then the H26 allowlist.

import { ID_PATTERN, PY_SPACE_CHARACTER, refuse, strip } from "@/lib/aiw/html-contract/characters"

import { checkAllowed, fullMatch, NUMBER } from "./css-allowlist"
import type { Token } from "./css-lexer"
import { COLOR_FUNCTIONS, COLOR_TOKENS, MIN_CONTRAST, NAMED_COLORS, THEMES } from "./rules"

const EXTERNAL_FUNCTIONS = ["url", "image", "image-set", "src", "expression", "element"]
const GENERATING_FUNCTIONS = ["counter", "counters", "attr", "symbols"]
const BOUNDED = new Set([
  "display", "visibility", "opacity", "font-size", "line-height", "letter-spacing", "overflow", "overflow-x",
  "overflow-y", "overflow-block", "overflow-inline", "width", "height", "max-width", "max-height", "inline-size",
  "block-size", "max-inline-size", "max-block-size", "flex-direction", "flex-wrap", "grid-auto-flow", "float",
  "content", "list-style", "list-style-type", "position", "margin", "box-direction", "outline-offset",
  "outline-width", "word-spacing", "border-image-width",
])
// H24: shadow bounds in px (offset, blur, spread); null: no spread length.
const SHADOWS: ReadonlyMap<string, readonly [number, number, number | null]> = new Map([["box-shadow", [8, 8, 4]], ["text-shadow", [2, 2, null]]])
// Outline width at most 4px; `thick` is 5px in browsers.
const OUTLINE_WIDTHS = new Set(["thin", "medium"])
// Shorthands that set a bounded longhand; `inset` and `list-style` have their own rules.
const SHORTHANDS = new Set(["font", "flex-flow", "grid", "grid-area", "grid-template"])
const ZERO_SIZE = new Set(["width", "height", "max-width", "max-height", "inline-size", "block-size", "max-inline-size", "max-block-size"])
const WIDE_KEYWORDS = new Set(["inherit", "initial", "unset", "revert", "revert-layer"])
// The border-image shorthand can carry border-image-outset (H24).
const OVERLAY = new Set(["top", "right", "bottom", "left", "z-index", "clip", "text-indent", "translate", "rotate", "scale", "filter",
  "backdrop-filter", "mix-blend-mode", "box-reflect", "border-image", "border-image-outset"])
const REORDER = new Set(["order", "box-ordinal-group", "grid-template-areas", "direction", "unicode-bidi", "writing-mode"])
const COLOR_PROPERTY = new RegExp("^(?:(?:.*-)?color|background(?:-image)?|border(?:-(?:top|right|bottom|left|block|inline)(?:-(?:start|end))?)?" +
  "|outline|box-shadow|text-shadow|text-decoration|column-rule|fill|stroke|text-emphasis|caret)$")
const WEBKIT_TEXT_PAINT = new Set(["-webkit-text-fill-color", "-webkit-text-stroke", "-webkit-text-stroke-color", "-webkit-text-stroke-width"])
const STARTS_NUMERIC = /^[+-]?[0-9.]/

export const isSpace = (token: Token) => token.kind === "delim" && PY_SPACE_CHARACTER.test(token.value)

/** Normalized text: decoded identifiers, source strings, single spaces. */
export function words(tokens: readonly Token[]): string {
  const parts: string[] = []
  for (const token of tokens) {
    if (isSpace(token)) {
      if (parts.length > 0 && parts.at(-1) !== " ") parts.push(" ")
    } else {
      parts.push(token.kind === "string" ? token.text : token.value)
    }
  }
  return strip(parts.join(""))
}

/**
 * Each function call as [lowercased name, token index]. Whitespace before "("
 * and an escaped "(" inside a name still count as a call.
 */
export function functions(tokens: readonly Token[]): Array<[string, number]> {
  const calls: Array<[string, number]> = []
  let name: [string, number] | null = null
  tokens.forEach((token, index) => {
    if (token.kind === "ident") {
      const lower = token.value.toLowerCase()
      for (const part of lower.split("(").slice(0, -1)) calls.push([part, index])
      name = [lower, index]
    } else if (token.kind === "delim" && token.value === "(" && name) {
      calls.push(name)
      name = null
    } else if (!isSpace(token)) {
      name = null
    }
  })
  return calls
}

// Indices of `url(#id)` calls whose id names an SVG element of kind.
function fragmentUrls(tokens: readonly Token[], kind: string | null, fragments: ReadonlyMap<string, string>): Set<number> {
  const allowed = new Set<number>()
  for (let index = 0; index < tokens.length - 4; index += 1) {
    const [url, opening, hash, name, closing] = tokens.slice(index, index + 5)
    if (url.kind === "ident" && url.value.toLowerCase() === "url" && opening.value === "(" && hash.value === "#" &&
        name.kind === "ident" && closing.value === ")" && opening.kind === "delim" && hash.kind === "delim" &&
        closing.kind === "delim" && ID_PATTERN.test(name.value) && kind !== null && fragments.get(name.value) === kind) {
      for (let covered = index; covered < index + 5; covered += 1) allowed.add(covered)
    }
  }
  return allowed
}

export function checkFunctions(tokens: readonly Token[], allowed: ReadonlySet<number> = new Set()): void {
  const calls = functions(tokens)
  for (const [name, index] of calls) {
    if (EXTERNAL_FUNCTIONS.some((suffix) => name.endsWith(suffix)) && !allowed.has(index)) refuse("css_external")
  }
  for (const [name] of calls) {
    if (GENERATING_FUNCTIONS.some((suffix) => name.endsWith(suffix))) refuse("css_content")
  }
}

function parseNumber(value: string, units: string): [number, string] | null {
  const match = fullMatch(`(${NUMBER})(${units})`, value)
  return match ? [Number(match[1]), match[2]] : null
}

function lineHeightOk(value: string): boolean {
  if (value === "normal" || WIDE_KEYWORDS.has(value)) return true
  const parsed = parseNumber(value, "px|rem|em|%|")
  const minimum: Record<string, number> = { "": 1, px: 10, rem: 0.625, em: 1, "%": 100 }
  return parsed !== null && parsed[0] >= minimum[parsed[1]]
}

function letterSpacingOk(value: string): boolean {
  if (value === "normal" || WIDE_KEYWORDS.has(value)) return true
  const parsed = parseNumber(value, "[a-z]+|%|")
  return parsed !== null && (parsed[0] >= 0 || (parsed[1] === "em" && parsed[0] >= -0.05))
}

// A literal px length or a unitless zero; px keeps the bound at any font size.
function pxLength(word: string): number | null {
  const parsed = parseNumber(word, "px|")
  if (parsed === null || (parsed[1] === "" && parsed[0] !== 0)) return null
  return parsed[0]
}

const pySplit = (text: string) => text.split(/\s+/).filter(Boolean)

// One pass of re.sub(r'[a-z-]+\([^()]*\)', ' ', value): each named call with no
// parenthesis inside becomes a space. Scanned once, as the regex backtracks
// over every long name that no call follows.
function withoutCalls(value: string): string {
  const nextParen = new Int32Array(value.length + 1).fill(-1)
  for (let index = value.length - 1; index > 0; index -= 1) {
    nextParen[index - 1] = value[index] === "(" || value[index] === ")" ? index : nextParen[index]
  }
  const kept: string[] = []
  let name = 0
  for (let index = 0; index < value.length; index += 1) {
    const character = value[index]
    const close = character === "(" ? nextParen[index] : -1
    if (name > 0 && close >= 0 && value[close] === ")") {
      kept.length -= name
      kept.push(" ")
      index = close
      name = 0
      continue
    }
    kept.push(character)
    name = /[a-z-]/.test(character) ? name + 1 : 0
  }
  return kept.join("")
}

function outlineOk(value: string): boolean {
  const plain = withoutCalls(value)
  if (plain.includes("(")) return false
  for (const word of pySplit(plain)) {
    if (word === "thick") return false
    if (!OUTLINE_WIDTHS.has(word) && STARTS_NUMERIC.test(word)) {
      const length = pxLength(word)
      if (length === null || length < 0 || length > 4) return false
    }
  }
  return true
}

function shadowOk(base: string, value: string): boolean {
  if (value === "none" || WIDE_KEYWORDS.has(value)) return true
  const [offset, blur, spread] = SHADOWS.get(base)!
  const plain = withoutCalls(value)
  if (plain.includes("(")) return false
  for (const shadow of plain.split(",")) {
    const parts = pySplit(shadow)
    const lengths = parts.filter((word) => STARTS_NUMERIC.test(word)).map(pxLength)
    if (lengths.includes(null) || lengths.length < 2 || lengths.length > (spread === null ? 3 : 4)) return false
    const [x, y, radius, extent] = lengths as number[]
    if (parts.includes("inset") && spread === null) return false
    if (Math.abs(x) > offset || Math.abs(y) > offset) return false
    if (lengths.length > 2 && !(radius >= 0 && radius <= blur)) return false
    if (lengths.length > 3 && Math.abs(extent) > spread!) return false
  }
  return true
}

// The top and bottom values of a margin declaration (shorthand order: top, right, bottom, left).
function verticalMargins(base: string, parts: string[]): string[] {
  if (["margin-top", "margin-bottom", "margin-block", "margin-block-start", "margin-block-end"].includes(base)) return parts
  if (base === "margin" && parts.length >= 1 && parts.length <= 4) return parts.length < 3 ? [parts[0]] : [parts[0], parts[2]]
  return []
}

// The first argument of each var() call, or null when it is not an identifier.
function varArguments(value: readonly Token[]): Array<string | null> {
  const found: Array<string | null> = []
  value.forEach((token, index) => {
    if (token.kind !== "ident" || token.value.toLowerCase() !== "var") return
    // Read in place: a slice per var() is quadratic.
    let next = index + 1
    while (next < value.length && value[next].kind === "delim" && (isSpace(value[next]) || value[next].value === "(")) next += 1
    found.push(value[next]?.kind === "ident" ? value[next].value : null)
  })
  return found
}

/**
 * kinds: the subject kinds the declaration applies to (css-allowlist.ts).
 * `content` belongs to ::before and ::after, since `content:none` on an element
 * would hide its children; transform and opacity belong to shapes inside svg (H24).
 */
export function checkDeclaration(name: string, value: readonly Token[], kinds: ReadonlySet<string>, fragments: ReadonlyMap<string, string>, notes = false): void {
  const svg = kinds.size > 0 && [...kinds].every((kind) => kind === "svg" || kind === "shape")
  const shape = kinds.size === 1 && kinds.has("shape")
  const pseudo = kinds.size === 1 && kinds.has("pseudo")
  const prop = name.toLowerCase()
  const base = prop.replace(/^-(?:webkit|moz|ms|o)-/, "")
  const low = words(value).toLowerCase()
  const fragmentKind = svg ? ({ fill: "paint", stroke: "paint", "clip-path": "clip" } as Record<string, string>)[base] ?? null : null
  const fragment = fragmentUrls(value, fragmentKind, fragments)
  const callList = functions(value)
  const calls = callList.map(([call]) => call)
  // Function names and fragment ids are not keywords: `url(#red)` names no colour.
  const skip = new Set([...fragment, ...callList.map(([, index]) => index)])
  const terms = value.flatMap((token, index) => (token.kind === "ident" && !skip.has(index) ? [token.value.toLowerCase()] : []))
  const hasString = value.some((token) => token.kind === "string")

  if (prop.startsWith("--doc-") || prop.startsWith("--chart-")) refuse("color_literal")
  checkFunctions(value, fragment)
  if (SHADOWS.has(base) || base === "outline") {
    // Shadows and outlines take literal lengths; var() may name only a colour token.
    if (calls.some((call) => call !== "var" && !COLOR_FUNCTIONS.has(call)) || varArguments(value).some((argument) => argument === null || !COLOR_TOKENS.has(argument))) {
      refuse("css_unbounded")
    }
  } else if ((BOUNDED.has(base) || base.startsWith("margin")) && calls.length > 0) {
    refuse("css_unbounded")
  }
  if (SHORTHANDS.has(base)) refuse("css_unbounded")
  // css_content
  if (base === "content" && !(pseudo && (low === "none" || (value.length === 1 && value[0].kind === "string" && value[0].value === "")))) refuse("css_content")
  if ((base === "list-style" || base === "list-style-type") && hasString) refuse("css_content")
  if (["counter-reset", "counter-increment", "counter-set"].includes(base)) refuse("css_content")
  if ((base === "text-emphasis" || base === "text-emphasis-style") && (hasString || calls.includes("var"))) refuse("css_content")
  if (base === "hyphenate-character" && low !== "auto") refuse("css_content")
  // css_hidden_text
  if (base === "text-transform" && low !== "none" && low !== "uppercase") refuse("css_hidden_text")
  if (base === "visibility" && low !== "visible") refuse("css_hidden_text")
  if (["content-visibility", "text-overflow", "line-clamp", "zoom", "font-size-adjust", "text-security", "tab-size"].includes(base)) refuse("css_hidden_text")
  if (base === "opacity") {
    const parsed = parseNumber(low, "%|")
    if (!shape || parsed === null || parsed[0] / (parsed[1] ? 100 : 1) < 0.4) refuse("css_hidden_text")
  }
  if (base === "font-size") {
    const parsed = parseNumber(low, "px|rem")
    if (parsed === null || parsed[0] < (parsed[1] === "px" ? 10 : 0.625)) refuse("css_hidden_text")
  }
  if (base === "line-height" && !lineHeightOk(low)) refuse("css_hidden_text")
  if ((base === "letter-spacing" || base === "word-spacing") && !letterSpacingOk(low)) refuse("css_hidden_text")
  if (base.startsWith("overflow") && (terms.includes("hidden") || terms.includes("clip"))) refuse("css_hidden_text")
  if (ZERO_SIZE.has(base) && /^[+-]?(?:0+(?:\.0*)?|\.0+)(?:[a-z]+|%)?$/.test(low)) refuse("css_hidden_text")
  if (base === "color" && low === "transparent") refuse("css_hidden_text")
  // css_reorder
  // A vertical auto margin can push one item of a flex row below the next one.
  if (!pseudo && verticalMargins(base, pySplit(low)).includes("auto")) refuse("css_reorder")
  if (REORDER.has(base) || base.startsWith("grid-row") || base.startsWith("grid-column")) refuse("css_reorder")
  if (base === "flex-direction" && low.includes("-reverse")) refuse("css_reorder")
  if (base === "box-direction" && terms.includes("reverse")) refuse("css_reorder")
  if (base === "flex-wrap" && terms.includes("wrap-reverse")) refuse("css_reorder")
  if (base === "grid-auto-flow" && terms.includes("dense")) refuse("css_reorder")
  // An inline float can move a word ahead of earlier text.
  if (base === "float" && !svg) refuse("css_reorder")
  // css_overlay
  if (base === "position" && low !== "static") refuse("css_overlay")
  if (OVERLAY.has(base) || ["inset", "mask", "offset"].some((prefix) => base.startsWith(prefix)) || (base === "transform" && !shape)) refuse("css_overlay")
  if (SHADOWS.has(base) && !shadowOk(base, low)) refuse("css_overlay")
  if (base === "outline-offset" && !(((pxLength(low) ?? -1) >= 0) && (pxLength(low) ?? -1) <= 4)) refuse("css_overlay")
  if ((base === "outline" || base === "outline-width") && !outlineOk(low)) refuse("css_overlay")
  if (base === "border-image-width" && pySplit(low).some((word) => fullMatch(`${NUMBER}[a-z]+`, word) !== null && pxLength(word) === null)) refuse("css_overlay")
  if (base === "clip-path" && fragment.size !== value.length) refuse("css_overlay")
  if (base.startsWith("margin") && /(?:^|[\s,(])-\.?[0-9]/.test(low)) refuse("css_overlay")
  // color_literal
  if (WEBKIT_TEXT_PAINT.has(prop)) refuse("color_literal")
  const hexes = value.flatMap((token, index) => (token.kind === "delim" && token.value === "#" ? [index] : []))
  if (hexes.some((index) => !fragment.has(index)) || calls.some((call) => COLOR_FUNCTIONS.has(call))) refuse("color_literal")
  const custom = prop.startsWith("--")
  if (custom || COLOR_PROPERTY.test(base) || calls.some((call) => call.endsWith("gradient"))) {
    if (terms.some((term) => NAMED_COLORS.has(term) || ((term.startsWith("-webkit-") || term.startsWith("-moz-")) && !custom))) refuse("color_literal")
    if (!custom) {
      if (terms.some((term) => WIDE_KEYWORDS.has(term) && term !== "inherit")) refuse("color_literal")
      if (varArguments(value).some((argument) => argument === null || !COLOR_TOKENS.has(argument))) refuse("color_literal")
    }
  }
  // A background equal to the text colour hides the element's own text.
  if (base.startsWith("background") && terms.includes("currentcolor")) refuse("css_same_color")
  checkAllowed(name, low, calls, kinds, notes)
}

/** The token a color value resolves to: the first var() argument. Every token is defined, so a fallback never applies. */
function colorToken(value: readonly Token[]): string | null {
  return varArguments(value)[0] ?? null
}

function luminance(color: string): number {
  const linear = [1, 3, 5].map((index) => {
    const channel = Number.parseInt(color.slice(index, index + 2), 16) / 255
    return channel <= 0.04045 ? channel / 12.92 : ((channel + 0.055) / 1.055) ** 2.4
  })
  return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]
}

function contrast(first: string, second: string): number {
  const [darker, lighter] = [luminance(first), luminance(second)].sort((a, b) => a - b)
  return (lighter + 0.05) / (darker + 0.05)
}

// Text and background token pairs below MIN_CONTRAST in the light or the dark
// theme, as "text background"; a token on itself is the 1:1 case.
const LOW_CONTRAST = new Set([...COLOR_TOKENS].flatMap((text) => [...COLOR_TOKENS].flatMap((background) =>
  Object.values(THEMES).some((theme) => contrast(theme[text], theme[background]) < MIN_CONTRAST) ? [`${text} ${background}`] : [])))

/** One block may not set a text token and a background token that are hard to read together in either theme. */
export function checkSameColor(declarations: ReadonlyArray<readonly [string, readonly Token[]]>): void {
  const colors = declarations.flatMap(([name, value]) => (name.toLowerCase() === "color" ? [colorToken(value)] : [])).filter((token) => token !== null)
  for (const [name, value] of declarations) {
    if (name.toLowerCase() !== "background" && name.toLowerCase() !== "background-color") continue
    const used = value.filter((token) => token.kind === "ident" && COLOR_TOKENS.has(token.value)).map((token) => token.value)
    if (colors.some((color) => used.some((background) => LOW_CONTRAST.has(`${color} ${background}`)))) refuse("css_same_color")
  }
}
