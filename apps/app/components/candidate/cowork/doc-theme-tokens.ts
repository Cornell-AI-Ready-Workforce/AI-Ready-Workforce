import { createContext } from "react"

import type { ResolvedTheme } from "@/lib/theme"

import type { DocLook } from "@/lib/aiw/cowork-session"
import { RULE_TABLE } from "@/lib/aiw/output-html/rule-table"

// The H10 document tokens (architecture/output-html-v1.md § Styles). Stored
// HTML names the tokens only; the app owns the values for each theme. The
// values live in the shared rule table, where the server's contrast check
// reads them; DESIGN.md holds the contrast floors. Source frames and the output renderer
// share this module.
const DOC_THEME_TOKENS = RULE_TABLE.theme satisfies Record<ResolvedTheme, Record<`--${string}`, string>>

/** The session's look (policy.cowork_brief.look), or none. */
export const DocLookContext = createContext<DocLook | undefined>(undefined)

/**
 * The theme's token values. A look replaces the three accent values in place,
 * and its font family becomes --doc-font, which the profile stylesheets draw.
 */
export function docTokenValues(theme: ResolvedTheme, look?: DocLook): Record<`--${string}`, string> {
  const accents = look ? Object.fromEntries(Object.entries(look[theme]).map(([token, value]) => [`--${token}`, value])) : {}
  return { ...DOC_THEME_TOKENS[theme], ...accents, ...(look?.font_family ? { "--doc-font": look.font_family } : {}) }
}

/** The theme's token declarations, for a rule body: `color-scheme` and every token. */
export function docTokenDeclarations(theme: ResolvedTheme, look?: DocLook): string {
  const tokens = Object.entries(docTokenValues(theme, look)).map(([name, value]) => `${name}:${value}`)
  return [`color-scheme:${theme}`, ...tokens].join(";")
}
