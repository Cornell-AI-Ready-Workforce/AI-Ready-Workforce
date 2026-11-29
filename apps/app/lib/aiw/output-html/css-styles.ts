// output_html_styles.py: the H13 stylesheet and style-attribute checks. Rule
// bodies parse recursively, so @media and @supports contents get the same
// checks; the validator never computes the cascade.

import { refuse } from "@/lib/aiw/html-contract/characters"

import { selectorKind } from "./css-allowlist"
import { checkDeclaration, checkFunctions, checkSameColor, isSpace, words } from "./css-declarations"
import { CssLexError, tokenize, type Token } from "./css-lexer"

export type Declaration = { name: string; value: Token[]; raw: string }
// at: the lowercased at-rule name, null for a style rule; body: child rules,
// declarations, or null for statements and skipped blocks.
type Rule =
  | { at: null; prelude: Token[]; body: Declaration[] }
  | { at: string; prelude: Token[]; body: Rule[] | null }

const MAX_NESTING = 8
const MAX_SELECTOR_NESTING = 8

const is = (token: Token | undefined, characters: string) => token !== undefined && token.kind === "delim" && characters.includes(token.value)
// Python's True - False arithmetic on bracket tokens.
const depthChange = (token: Token) => (is(token, "([") ? 1 : 0) - (is(token, ")]") ? 1 : 0)

function stripTokens(tokens: Token[]): Token[] {
  let start = 0
  let end = tokens.length
  while (start < end && isSpace(tokens[start])) start += 1
  while (end > start && isSpace(tokens[end - 1])) end -= 1
  return tokens.slice(start, end)
}

// Tracks ( and [ as the CSS parser does; a brace inside them, or a closer
// that does not match, would make the browser group rules differently.
function nest(token: Token, stack: string[]): void {
  if (is(token, "([")) {
    stack.push(token.value === "(" ? ")" : "]")
  } else if (is(token, ")]")) {
    if (stack.length === 0 || stack.pop() !== token.value) refuse("css_declaration")
  } else if (stack.length > 0 && is(token, "{}")) {
    refuse("css_declaration")
  }
}

function lex(css: string): Token[] {
  if (css.includes("<")) refuse("unsafe_css")
  let tokens: Token[]
  try {
    tokens = tokenize(css).filter((token) => token.kind !== "comment")
  } catch (error) {
    if (error instanceof CssLexError) refuse("unsafe_css")
    throw error
  }
  tokens.forEach((token, index) => {
    if (!is(token, "!")) return
    // The next token that is not a space, read in place: a slice per "!" is quadratic.
    let next = index + 1
    while (next < tokens.length && isSpace(tokens[next])) next += 1
    if (tokens[next]?.kind === "ident" && tokens[next].value.toLowerCase() === "important") refuse("unsafe_css")
  })
  return tokens
}

function declarations(css: string, tokens: Token[], from: number, closing: boolean): [Declaration[], number] {
  const found: Declaration[] = []
  let start = from
  const stack: string[] = []
  for (let index = from; ; index += 1) {
    let token: Token | null = null
    if (index === tokens.length) {
      if (closing || stack.length > 0) refuse("css_declaration")
    } else {
      token = tokens[index]
      nest(token, stack)
      // Nested rules would escape the selector checks.
      if (is(token, "{") || (is(token, "}") && !closing)) refuse("css_declaration")
    }
    if (token === null || (stack.length === 0 && is(token, ";}"))) {
      const chunk = stripTokens(tokens.slice(start, index))
      if (chunk.length > 0) {
        const colon = chunk.findIndex((part) => is(part, ":"))
        const name = colon > 0 ? stripTokens(chunk.slice(0, colon)) : []
        const value = colon > 0 ? stripTokens(chunk.slice(colon + 1)) : []
        if (name.length !== 1 || name[0].kind !== "ident" || value.length === 0) refuse("css_declaration")
        found.push({ name: name[0].value, value, raw: css.slice(value[0].start, value.at(-1)!.end) })
      }
      start = index + 1
      if (token === null || token.value === "}") return [found, index + 1]
    }
  }
}

function skipBlock(tokens: Token[], from: number): number {
  let depth = 1
  for (let index = from; index < tokens.length; index += 1) {
    if (is(tokens[index], "{")) depth += 1
    else if (is(tokens[index], "}")) {
      depth -= 1
      if (depth === 0) return index + 1
    }
  }
  refuse("css_declaration")
}

// Rules; @media and @supports nest at most MAX_NESTING levels.
function rules(css: string, tokens: Token[], from: number, depth: number): [Rule[], number] {
  const nested = depth > 0
  const found: Rule[] = []
  let index = from
  for (;;) {
    while (index < tokens.length && isSpace(tokens[index])) index += 1
    if (index === tokens.length) {
      if (nested) refuse("css_declaration")
      return [found, index]
    }
    if (is(tokens[index], "}")) {
      if (!nested) refuse("css_declaration")
      return [found, index + 1]
    }
    const start = index
    const stack: string[] = []
    while (index < tokens.length && (stack.length > 0 || !is(tokens[index], "{;}"))) {
      nest(tokens[index], stack)
      index += 1
    }
    const prelude = tokens.slice(start, index)
    if (prelude.length === 0 || stack.length > 0 || index === tokens.length || is(tokens[index], "}")) refuse("css_declaration")
    let at: string | null = null
    if (is(prelude[0], "@")) {
      if (prelude.length < 2 || prelude[1].kind !== "ident") refuse("css_declaration")
      at = prelude[1].value.toLowerCase()
    } else if (is(tokens[index], ";")) {
      refuse("css_declaration")
    }
    if (is(tokens[index], ";")) {
      found.push({ at: at!, prelude, body: null })
      index += 1
    } else if (at === "media" || at === "supports") {
      if (depth >= MAX_NESTING) refuse("css_at_rule")
      const [children, after] = rules(css, tokens, index + 1, depth + 1)
      found.push({ at, prelude, body: children })
      index = after
    } else if (at !== null) {
      found.push({ at, prelude, body: null })
      index = skipBlock(tokens, index + 1)
    } else {
      const [body, after] = declarations(css, tokens, index + 1, true)
      found.push({ at: null, prelude, body })
      index = after
    }
  }
}

function selectorList(prelude: Token[]): Token[][] {
  const selectors: Token[][] = []
  let current: Token[] = []
  let depth = 0
  for (const token of prelude) {
    depth += depthChange(token)
    if (depth === 0 && is(token, ",")) {
      selectors.push(stripTokens(current))
      current = []
    } else {
      current.push(token)
    }
  }
  selectors.push(stripTokens(current))
  return selectors
}

// The kind every positive :is()/:where() branch proves, or null when the
// branches are mixed or unknown. Only a group at the compound's top level
// counts: one inside :not(), :has(), :nth-child(... of ...) or an attribute
// bracket proves nothing.
function branchesKind(compound: Token[], depth: number): string | null {
  const kinds = new Set<string>()
  let outer = 0
  for (let index = 0; index < compound.length - 2; index += 1) {
    const name = compound[index + 1]
    if (outer !== 0 || !is(compound[index], ":") || name.kind !== "ident" || !["is", "where"].includes(name.value.toLowerCase()) || !is(compound[index + 2], "(")) {
      outer += depthChange(compound[index])
      continue
    }
    let level = 0
    let end = index + 2
    for (; end < compound.length; end += 1) {
      level += depthChange(compound[end])
      if (level === 0) break
    }
    // Python's for loop leaves the last index when it never breaks.
    end = Math.min(end, compound.length - 1)
    for (const branch of selectorList(compound.slice(index + 3, end))) kinds.add(subjectKind(branch, depth + 1))
    index = end
  }
  const elementKinds = [...kinds].filter((kind) => !["any", "pseudo", "marker", "other"].includes(kind))
  return kinds.size === 1 && elementKinds.length > 0 ? elementKinds[0] : null
}

// The element kind of the last compound selector: its type selector, its
// pseudo-element (single-colon :before and :after included), or the kind its
// :is()/:where() branches agree on (nesting limited, else unknown).
function subjectKind(selector: Token[], depth = 0): string {
  let start = 0
  let level = 0
  selector.forEach((token, index) => {
    level += depthChange(token)
    if (level === 0 && (isSpace(token) || is(token, ">+~"))) start = index + 1
  })
  const compound = stripTokens(selector.slice(start))
  let pseudo: string | null = null
  level = 0
  for (let index = 1; index < compound.length; index += 1) {
    const token = compound[index]
    level += depthChange(compound[index - 1])
    if (level === 0 && token.kind === "ident" && is(compound[index - 1], ":")) {
      const name = token.value.toLowerCase()
      const double = index > 1 && is(compound[index - 2], ":")
      if (double || ["before", "after", "first-letter", "first-line"].includes(name)) pseudo = name
    }
  }
  const tag = compound[0]?.kind === "ident" ? compound[0].value.toLowerCase() : null
  if (tag === null && pseudo === null && depth < MAX_SELECTOR_NESTING) {
    const branches = branchesKind(compound, depth)
    if (branches !== null) return branches
  }
  return selectorKind(tag, pseudo)
}

function checkRule(rule: Rule, top: boolean, fragments: ReadonlyMap<string, string>): void {
  if (rule.at !== null) {
    if (rule.at === "import" || rule.at === "font-face") refuse("css_external")
    if (rule.at === "counter-style") refuse("css_content")
    if ((rule.at !== "media" && rule.at !== "supports") || rule.body === null) refuse("css_at_rule")
    checkFunctions(rule.prelude)
    for (const child of rule.body) checkRule(child, false, fragments)
    return
  }
  const selectors = selectorList(rule.prelude)
  for (const selector of selectors) {
    if (selector.length === 0) refuse("css_declaration")
    checkFunctions(selector)
    selector.slice(1).forEach((second, index) => {
      if (is(selector[index], ":") && second.kind === "ident" && ["host", "host-context", "slotted", "part"].includes(second.value.toLowerCase())) {
        refuse("css_host")
      }
    })
  }
  const kinds = new Set(selectors.map((selector) => subjectKind(selector)))
  const notes = top && selectors.length === 1 && words(selectors[0]) === "aside[data-notes]"
  for (const declaration of rule.body) checkDeclaration(declaration.name, declaration.value, kinds, fragments, notes)
  checkSameColor(rule.body.map((declaration) => [declaration.name, declaration.value] as const))
}

/** Checks the document stylesheet; fragments maps SVG ids to "paint" or "clip". */
export function checkStylesheet(css: string, profile: string, fragments: ReadonlyMap<string, string>): void {
  const [found] = rules(css, lex(css), 0, 0)
  let aspectRatio = false
  for (const rule of found) {
    checkRule(rule, true, fragments)
    if (rule.at !== null || !selectorList(rule.prelude).some((selector) => words(selector) === "section[data-slide]")) continue
    for (const declaration of rule.body) {
      if (declaration.name.toLowerCase() === "aspect-ratio") aspectRatio = /^16\s*\/\s*9$/.test(words(declaration.value))
    }
  }
  if (profile === "deck" && !aspectRatio) refuse("slide_aspect_ratio")
}

export function styleDeclarations(value: string): Declaration[] {
  return declarations(value, lex(value), 0, false)[0]
}

/** The lowercased property names a validated stylesheet declares, @media and @supports bodies included. */
export function declaredProperties(css: string): Set<string> {
  const names = new Set<string>()
  const visit = (list: Rule[]) => {
    for (const rule of list) {
      if (rule.at === null) for (const declaration of rule.body) names.add(declaration.name.toLowerCase())
      else if (rule.body !== null) visit(rule.body)
    }
  }
  visit(rules(css, lex(css), 0, 0)[0])
  return names
}

export function checkStyleAttribute(value: string, kind: string, fragments: ReadonlyMap<string, string>): void {
  const found = styleDeclarations(value)
  for (const declaration of found) checkDeclaration(declaration.name, declaration.value, new Set([kind]), fragments)
  checkSameColor(found.map((declaration) => [declaration.name, declaration.value] as const))
}

/**
 * A validated stylesheet with each :root pseudo-class in a style rule's
 * selector replaced, so the document's root rules apply to a mounted wrapper.
 */
export function replaceRootSelectors(css: string, replacement: string): string {
  const ranges: Array<readonly [number, number]> = []
  const visit = (list: Rule[]) => {
    for (const rule of list) {
      if (rule.at !== null) {
        if (rule.body !== null) visit(rule.body)
        continue
      }
      rule.prelude.forEach((token, index) => {
        const name = rule.prelude[index + 1]
        if (is(token, ":") && !is(rule.prelude[index - 1], ":") && name?.kind === "ident" && name.value.toLowerCase() === "root") {
          ranges.push([token.start, name.end])
        }
      })
    }
  }
  visit(rules(css, lex(css), 0, 0)[0])
  let replaced = ""
  let copied = 0
  for (const [start, end] of ranges) {
    replaced += css.slice(copied, start) + replacement
    copied = end
  }
  return replaced + css.slice(copied)
}
