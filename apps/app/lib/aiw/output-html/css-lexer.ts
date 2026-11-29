// css_lexer.py: tokenizing, comment removal and escape decoding. The policy
// modules own every refusal; CssLexError becomes their own rule. The frozen
// deck mirror keeps its own scanner (deck-sanitize.ts), which predates this
// shared lexical layer on the server.

export class CssLexError extends Error {
  constructor() {
    super("css lex error")
  }
}

export type Token = {
  kind: "comment" | "string" | "ident" | "delim"
  start: number
  end: number
  // Decoded identifier (case kept), decoded string body, or the delimiter character.
  value: string
  // Source text; comments inside an identifier become spaces, so offsets stay fixed.
  text: string
}

const HEX_DIGIT = /[0-9a-fA-F]/

function skipComments(css: string, start: number): number {
  let index = start
  while (css.startsWith("/*", index)) {
    const end = css.indexOf("*/", index + 2)
    if (end < 0) throw new CssLexError()
    index = end + 2
  }
  return index
}

function decodeEscape(css: string, start: number, inString: boolean): [string, number] {
  let index = start + 1
  if (!inString) index = skipComments(css, index)
  if (index === css.length) throw new CssLexError()
  if (css[index] === "\n" || css[index] === "\f") {
    if (!inString) throw new CssLexError()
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

function identifierCharacter(character: string): boolean {
  return /[A-Za-z0-9_-]/.test(character) || character.charCodeAt(0) >= 0x80
}

/**
 * Splits CSS into one token list. Comments inside identifiers join their
 * parts, so `ur/**\/l` decodes as `url`; escapes decode before any policy check.
 */
export function tokenize(css: string): Token[] {
  const tokens: Token[] = []
  let index = 0
  while (index < css.length) {
    const start = index
    const character = css[index]
    if (css.startsWith("/*", index)) {
      index = skipComments(css, index)
      tokens.push({ kind: "comment", start, end: index, value: "", text: " ".repeat(index - start) })
      continue
    }
    if (character === '"' || character === "'") {
      index += 1
      let decoded = ""
      while (index < css.length && css[index] !== character) {
        if (css[index] === "\n" || css[index] === "\f") throw new CssLexError()
        if (css[index] === "\\") {
          const [value, after] = decodeEscape(css, index, true)
          decoded += value
          index = after
        } else {
          decoded += css[index]
          index += 1
        }
      }
      if (index === css.length) throw new CssLexError()
      index += 1
      tokens.push({ kind: "string", start, end: index, value: decoded, text: css.slice(start, index) })
      continue
    }
    if (identifierCharacter(character) || character === "\\") {
      let decoded = ""
      let text = ""
      let pieceStart = index
      while (index < css.length) {
        if (css.startsWith("/*", index)) {
          text += css.slice(pieceStart, index)
          const commentStart = index
          index = skipComments(css, index)
          text += " ".repeat(index - commentStart)
          pieceStart = index
        } else if (css[index] === "\\") {
          const [value, after] = decodeEscape(css, index, false)
          decoded += value
          index = after
        } else if (identifierCharacter(css[index])) {
          decoded += css[index]
          index += 1
        } else {
          break
        }
      }
      text += css.slice(pieceStart, index)
      tokens.push({ kind: "ident", start, end: index, value: decoded, text })
      continue
    }
    tokens.push({ kind: "delim", start, end: index + 1, value: character, text: character })
    index += 1
  }
  return tokens
}
