// app/content/font_families.py: the font-family grammar that set_font and a
// scenario look (document-looks.md) share.

import { strip } from "@/lib/aiw/html-contract/characters"

const NAME = "-?[A-Za-z_][A-Za-z0-9_-]*"
const FAMILY = `(?:"[^"\\\\<\\n]*"|'[^'\\\\<\\n]*'|${NAME}(?: +${NAME})*)`
const FAMILY_LIST = new RegExp(`^ *${FAMILY}(?: *, *${FAMILY})* *$`)
const FAMILY_KEYWORDS = new Set(["inherit", "initial", "unset", "revert", "revert-layer", "default"])

export function validFontFamily(value: unknown): value is string {
  if (typeof value !== "string" || [...value].length > 200 || !FAMILY_LIST.test(value)) return false
  return !value.split(",").some((item) => FAMILY_KEYWORDS.has(strip(item).toLowerCase()))
}
