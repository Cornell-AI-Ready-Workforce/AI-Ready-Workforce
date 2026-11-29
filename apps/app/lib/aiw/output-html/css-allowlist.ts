// output_html_allowlist.py, the H26 CSS allowlist: properties and values per
// subject kind. A declaration passes only when every kind allows the property
// and its value. The refusal checks in css-declarations.ts run first.

import { refuse } from "@/lib/aiw/html-contract/characters"

import { RULE_TABLE } from "./rule-table"
import { SVG_TAGS } from "./rules"

export const NUMBER = "[+-]?(?:[0-9]+(?:\\.[0-9]*)?|\\.[0-9]+)"
const LENGTH_UNITS = "px|em|rem|%|ch|ex|vw|vh|vmin|vmax"
const CSS = RULE_TABLE.css
const KINDS_BY_TAG: ReadonlyMap<string, string> = new Map(
  Object.entries(CSS.tag_kinds).flatMap(([kind, tags]) => tags.map((tag): [string, string] => [tag, kind])),
)
const KIND_GROUPS: ReadonlyMap<string, readonly string[]> = new Map(Object.entries(CSS.kind_groups))
const DISPLAYS: ReadonlyMap<string, readonly string[]> = new Map(Object.entries(CSS.displays))
const KNOWN_DISPLAYS = new Set([...[...DISPLAYS.values()].flat(), ...CSS.other_displays])
// Placement and self-alignment move items out of document order.
const REORDERING: ReadonlySet<string> = new Set(CSS.reordering)
const HIDING: ReadonlySet<string> = new Set(CSS.hiding)
const ALIGN = "(?:(?:safe|unsafe) )?(?:start|end|center|flex-start|flex-end|left|right)"

type Value = { low: string; words: string[]; calls: string[] }
type Check = (value: Value) => boolean
type Entry = readonly [ReadonlySet<string>, ReadonlySet<string>, Check]

export function fullMatch(pattern: string, text: string): RegExpExecArray | null {
  return new RegExp(`^(?:${pattern})$`).exec(text)
}

// output_html_allowlist.py's _outside: each balanced call or parenthesized
// group, with the name before it, becomes one space; a ")" left over gives
// null. The server replaces innermost groups until none is left; one pass with
// a stack gives the same text in linear time.
function outsideCalls(text: string): string | null {
  const kept: string[] = []
  const opened: number[] = []
  for (const character of text) {
    if (character === "(") {
      let start = kept.length
      while (start > 0 && /[a-z-]/.test(kept[start - 1])) start -= 1
      opened.push(start)
      kept.push(character)
    } else if (character === ")" && opened.length > 0) {
      kept.length = opened.pop()!
      kept.push(" ")
    } else {
      kept.push(character)
    }
  }
  const low = kept.join("")
  return low.includes(")") ? null : low
}

function isLength(word: string, units = LENGTH_UNITS, negative = false): boolean {
  const match = fullMatch(`(${NUMBER})(${units})`, word)
  return word === "0" || (match !== null && (negative || Number(match[1]) >= 0))
}

export function pxAtMost(word: string, limit: number): boolean {
  const match = fullMatch(`(${NUMBER})(px)`, word)
  return word === "0" || (match !== null && Number(match[1]) >= 0 && Number(match[1]) <= limit)
}

const all = (allowed: readonly string[], { lengths = false, count = 4 } = {}): Check => (value) =>
  value.words.length > 0 && value.words.length <= count && value.words.every((word) => allowed.includes(word) || (lengths && isLength(word)))
const one = (...allowed: string[]): Check => (value) => allowed.includes(value.low)
const anything: Check = () => true
const isNumber = (word: string) => /^[0-9]+(?:\.[0-9]+)?$/.test(word)
const number: Check = (value) => value.words.length === 1 && isNumber(value.words[0])
const keywordsOnly = (...allowed: string[]): Check => (value) => value.words.every((word) => allowed.includes(word))

function weight(value: Value): boolean {
  return ["normal", "bold", "bolder", "lighter"].includes(value.low) ||
    (/^[0-9]{1,4}$/.test(value.low) && Number(value.low) >= 1 && Number(value.low) <= 1000)
}

function decorationThickness(word: string): boolean {
  return word === "auto" || word === "from-font" || pxAtMost(word, 4)
}

// Track sizes only: no named lines, no areas, no subgrid.
function tracks(value: Value): boolean {
  if (/["'[]/.test(value.low)) return false
  const words = value.low.split(/[\s,()]+/).filter(Boolean)
  return words.every((word) => ["auto", "min-content", "max-content", "auto-fill", "auto-fit", "minmax", "repeat", "fit-content"].includes(word) ||
    isLength(word, `${LENGTH_UNITS}|fr`) || /^[0-9]+$/.test(word))
}

function flex(value: Value): boolean {
  if (["none", "auto", "initial"].includes(value.low)) return true
  return value.words.length > 0 && value.words.length <= 3 &&
    value.words.every((word) => isNumber(word) || isLength(word) || word === "auto" || word === "content")
}

// A var() token (checked by color_literal) or one colour keyword.
function color(value: Value): boolean {
  return value.words.length <= 1 && value.words.every((word) => ["currentcolor", "inherit", "transparent"].includes(word)) &&
    (value.words.length > 0 || value.calls.length > 0)
}

// Container alignment moves items together and keeps their order in a row; per-item offsets are refused.
const align = (allowed: readonly string[]): Check => {
  const pattern = [...allowed, ALIGN].join("|")
  return (value) => fullMatch(pattern, value.low) !== null
}

function border(allowed: readonly string[]): Check {
  return (value) => (value.words.length > 0 && value.words.length <= 3 && value.words.every((word) => allowed.includes(word) || isLength(word))) ||
    (value.words.length === 0 && value.calls.length === 1 && value.calls[0] === "var")
}

type Args = { values?: readonly string[]; lengths?: boolean; count?: number }
// Named value checks for the rule table's property entries (output_html_allowlist.py CHECKS).
const CHECKS: ReadonlyMap<string, (args: Args) => Check> = new Map<string, (args: Args) => Check>([
  ["anything", () => anything],
  ["one", ({ values = [] }) => one(...values)],
  ["all", ({ values = [], lengths, count }) => all(values, { lengths, count })],
  ["keywords_only", ({ values = [] }) => keywordsOnly(...values)],
  ["first_word", ({ values = [] }) => (value) => values.includes(value.words[0])],
  ["number", () => number],
  ["weight", () => weight],
  ["color", () => color],
  ["tracks", () => tracks],
  ["flex", () => flex],
  ["align", ({ values = [] }) => align(values)],
  ["border", ({ values = [] }) => border(values)],
  ["text_decoration", ({ values = [] }) => (value) => value.words.every((word) => values.includes(word) || decorationThickness(word))],
  ["decoration_thickness", () => (value) => decorationThickness(value.low)],
  // Template additions: slides need aspect-ratio (contract).
  ["aspect_ratio", () => (value) => value.low === "auto" || fullMatch("[0-9]+(?:\\.[0-9]+)?(?: ?/ ?[0-9]+(?:\\.[0-9]+)?)?", value.low) !== null],
  ["number_or_length", () => (value) => number(value) || all([], { lengths: true, count: 1 })(value)],
  ["dasharray", () => (value) => value.low === "none" || value.words.every((word) => isLength(word) || isNumber(word))],
])

const kinds = (names: readonly string[]): ReadonlySet<string> =>
  new Set(names.flatMap((name) => (name.startsWith("@") ? KIND_GROUPS.get(name.slice(1))! : [name])))

type PropertySpec = { kinds: readonly string[]; functions?: readonly string[]; check: string; args?: Args }
// Property: kinds, allowed functions, value check. Bounds in css-declarations.ts already ran.
const PROPERTIES: ReadonlyMap<string, Entry> = new Map(
  Object.entries(CSS.properties as Readonly<Record<string, PropertySpec>>).map(([name, spec]): [string, Entry] =>
    [name, [kinds(spec.kinds), new Set(spec.functions ?? []), CHECKS.get(spec.check)!(spec.args ?? {})]]),
)
const SIDE = "(?:-(?:top|right|bottom|left|block|inline)(?:-start|-end)?)?"
const FAMILIES: ReadonlyArray<readonly [RegExp, string]> = [
  [/^margin-(?:top|right|bottom|left|block|inline)(?:-start|-end)?$/, "margin"],
  [/^padding-(?:top|right|bottom|left|block|inline)(?:-start|-end)?$/, "padding"],
  [new RegExp(`^border${SIDE}$`), "border"],
  [new RegExp(`^border${SIDE}-width$`), "border-width"],
  [new RegExp(`^border${SIDE}-style$`), "border-style"],
  [new RegExp(`^border${SIDE}-color$`), "border-color"],
  [/^border-(?:top|bottom|start|end)-(?:left|right|start|end)-radius$/, "border-radius"],
]

export function elementKind(tag: string, inSvg: boolean): string {
  if (inSvg || tag === "svg") return tag === "svg" ? "svg" : "shape"
  return KINDS_BY_TAG.get(tag) ?? "any"
}

export function selectorKind(compoundTag: string | null, pseudo: string | null): string {
  if (pseudo !== null) return pseudo === "before" || pseudo === "after" ? "pseudo" : pseudo === "marker" ? "marker" : "other"
  if (compoundTag === null) return "any"
  return KINDS_BY_TAG.get(compoundTag) ?? (SVG_TAGS.has(compoundTag) ? "shape" : "any")
}

function displayRule(low: string, kind: string): string {
  if (kind === "head") return "css_content"
  if (["none", "contents", "table-column", "table-column-group"].includes(low)) return "css_hidden_text"
  if (low.split(/\s+/).includes("list-item")) return "css_content"
  return KNOWN_DISPLAYS.has(low) || low.startsWith("ruby") ? "css_reorder" : "css_hidden_text"
}

export function checkAllowed(name: string, low: string, calls: readonly string[], kinds: ReadonlySet<string>, notes: boolean): void {
  const base = name.toLowerCase()
  const found = PROPERTIES.get(base) ?? FAMILIES.flatMap(([pattern, family]) => (pattern.test(base) ? [PROPERTIES.get(family)!] : []))[0]
  const outside = outsideCalls(low)
  const value: Value = { low, words: (outside ?? "").split(/[\s,/]+/).filter(Boolean), calls: [...calls] }
  for (const kind of [...kinds].sort()) {
    if (base === "display") {
      if (DISPLAYS.get(kind)?.includes(low) || (notes && low === "none")) continue
      refuse(displayRule(low, kind))
    }
    if (found === undefined || !found[0].has(kind)) {
      refuse(REORDERING.has(base) ? "css_reorder" : HIDING.has(base) ? "css_hidden_text" : base === "vertical-align" ? "css_overlay" : "css_declaration")
    }
    if (kind === "pseudo" && (base === "width" || base === "height") && !pxAtMost(low, 48)) refuse("css_overlay")
    if (!calls.every((call) => found[1].has(call))) refuse("css_unbounded")
    if (outside === null || !found[2](value)) {
      const thickness = base.startsWith("text-decoration") && value.words.some((word) => isLength(word, "px") && !decorationThickness(word))
      refuse(thickness ? "css_overlay" : "css_declaration")
    }
  }
}
