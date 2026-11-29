// output_html_rules.py: the output_html_v1 vocabulary the browser mirror
// checks again. The tables come from the generated copy of the server's rule
// table (rule-table.ts); the patterns stay here and in the server code.

import { RULE_TABLE } from "./rule-table"

const LIMITS = RULE_TABLE.limits
const TAGS = RULE_TABLE.tags

export const MAX_BYTES = LIMITS.max_bytes
// libxml2 reads elements nested at most this deep (html is depth 1); an edit may not go deeper.
export const MAX_DEPTH = LIMITS.max_depth
// Characters (code points) in one attribute value.
export const MAX_ATTRIBUTE = LIMITS.max_attribute_chars
export const MAX_OPS = LIMITS.max_ops
export const PROFILES: readonly string[] = RULE_TABLE.profiles

export const TEXT_TAGS: ReadonlySet<string> = new Set(TAGS.text)
export const INLINE_TAGS: ReadonlySet<string> = new Set(TAGS.inline)
export const STRUCTURAL_TAGS: ReadonlySet<string> = new Set(TAGS.structural)
export const DOCUMENT_TAGS: ReadonlySet<string> = new Set(TAGS.document)
export const FLOW_TAGS: ReadonlySet<string> = new Set(TAGS.flow)
// lxml's HTML parser lowercases SVG names (linearGradient -> lineargradient).
export const SVG_TAGS: ReadonlySet<string> = new Set(TAGS.svg)
// H24: childless SVG shapes may self-close inside svg; lxml and browsers both parse them empty.
export const SVG_SELF_CLOSING: ReadonlySet<string> = new Set(TAGS.svg_self_closing)
export const SVG_ID_TAGS: ReadonlyMap<string, string> = new Map(Object.entries(RULE_TABLE.svg_id_tags))
export const SVG_ATTRIBUTES: ReadonlySet<string> = new Set(RULE_TABLE.svg_attributes)
export const PAINT_ATTRIBUTES: ReadonlySet<string> = new Set(RULE_TABLE.paint_attributes)
export const FORBIDDEN_TAGS: ReadonlySet<string> = new Set(TAGS.forbidden)
// Maps, so a tag such as "constructor" finds nothing.
export const ATTRIBUTES: ReadonlyMap<string, ReadonlySet<string>> = new Map(
  Object.entries(RULE_TABLE.attributes).map(([tag, names]): [string, ReadonlySet<string>] => [tag, new Set(names)]),
)
// HTML caps colspan at 1000 and rowspan at 65534; rowspan=0 would span the whole group.
export const SPAN_LIMITS: ReadonlyMap<string, number> = new Map(Object.entries(LIMITS.span))
export const SPAN_VALUE = /^[1-9][0-9]{0,4}$/
export const LAYOUTS: ReadonlySet<string> = new Set(RULE_TABLE.layouts)
export const CHART_KINDS: readonly string[] = RULE_TABLE.chart_kinds
export const MAX_SERIES = LIMITS.max_series
export const MAX_CHART_ROWS = LIMITS.max_chart_rows
// H26: a table's span area, sum of colspan x effective rowspan, bounds its projection.
export const MAX_TABLE_AREA = LIMITS.max_table_area
export const CHART_VALUE = /^[+-]?[$€£¥]?(?:[0-9]{1,3}(?:,[0-9]{3})*|[0-9]+)(?:\.[0-9]+)?%?$/
export const EMAIL_FIELDS: readonly string[] = RULE_TABLE.email_fields
export const REQUIRED_EMAIL_FIELDS: readonly string[] = RULE_TABLE.required_email_fields
export const COLOR_TOKENS: ReadonlySet<string> = new Set(RULE_TABLE.color_tokens)
// H10 token values per app theme; stored HTML names the tokens only.
export const THEMES: Readonly<Record<string, Readonly<Record<string, string>>>> = RULE_TABLE.theme
// WCAG 2 contrast ratio that a text token must reach on its block's background token.
export const MIN_CONTRAST = LIMITS.min_contrast
// CSS Color 4 named and system colours (including deprecated system colours).
export const NAMED_COLORS: ReadonlySet<string> = new Set(RULE_TABLE.named_colors)
export const COLOR_FUNCTIONS: ReadonlySet<string> = new Set(RULE_TABLE.color_functions)
// Each operation's allowed and required fields.
export const OP_FIELDS: ReadonlyMap<string, readonly [ReadonlySet<string>, ReadonlySet<string>]> = new Map(
  Object.entries(RULE_TABLE.op_fields).map(([kind, fields]): [string, readonly [ReadonlySet<string>, ReadonlySet<string>]] =>
    [kind, [new Set(fields.allowed), new Set(fields.required)]]),
)
