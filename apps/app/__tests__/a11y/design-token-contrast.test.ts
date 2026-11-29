/**
 * WCAG 2.1 AA color-contrast gate for the design tokens.
 *
 * jsdom has no layout engine, so axe's `color-contrast` rule can't run on
 * rendered DOM (see sample-assessments + rendered-components tests, which
 * disable it). Contrast is decidable at the *source*, though: this gate
 * computes the WCAG contrast ratio for the canonical token pairs and fails if
 * an approved content/status color regresses below its required level. That is
 * what re-enables contrast enforcement that the DOM-level scans cannot.
 *
 * `colors.text.muted` (#a49f92, tertiary hints/timestamps) is 2.40:1 on the
 * Pine paper canvas — below AA. The token can't change without design-spec
 * approval, so it is a tracked exemption: the test asserts it stays below AA
 * so that, if it is ever improved, this gate fails and reminds us to promote
 * it to the enforced set.
 */

import { readFileSync } from "node:fs"

import { describe, it, expect } from "vitest"
import { colors, registers } from "@/design/tokens"

import { appPath } from "../test-paths"

const AA_NORMAL = 4.5 // normal-size body text
const NON_TEXT = 3.0

// Tertiary hint text below AA; changing the token needs design-spec approval.
const KNOWN_BELOW_AA_TEXT = new Set(["muted"])

function channelLuminance(channel: number): number {
  const c = channel / 255
  return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4
}

type Rgb = readonly [number, number, number]

function hexToRgb(hex: string): Rgb {
  const h = hex.replace("#", "")
  return [
    parseInt(h.slice(0, 2), 16),
    parseInt(h.slice(2, 4), 16),
    parseInt(h.slice(4, 6), 16),
  ]
}

function relativeLuminance([r, g, b]: Rgb): number {
  return (
    0.2126 * channelLuminance(r) +
    0.7152 * channelLuminance(g) +
    0.0722 * channelLuminance(b)
  )
}

function contrastRatio(fg: Rgb, bg: Rgb): number {
  const l1 = relativeLuminance(fg)
  const l2 = relativeLuminance(bg)
  const [hi, lo] = l1 >= l2 ? [l1, l2] : [l2, l1]
  return (hi + 0.05) / (lo + 0.05)
}

function compositeOver(foreground: string, background: string): Rgb {
  const match = /^rgba\((\d+),\s*(\d+),\s*(\d+),\s*(0(?:\.\d+)?|1(?:\.0+)?)\)$/.exec(
    foreground,
  )
  if (!match) return hexToRgb(foreground)
  const alpha = Number(match[4])
  const foregroundChannels = match.slice(1, 4).map(Number)
  const backgroundChannels = hexToRgb(background)
  return backgroundChannels.map(
    (channel, index) => foregroundChannels[index] * alpha + channel * (1 - alpha),
  ) as unknown as Rgb
}

const CARD_SURFACES = {
  workroom: colors.surface.card,
  candidate: registers.candidate.surface.card,
}

// Status colours are register-invariant, so the portal card carries them too.
const STATUS_SURFACES = { ...CARD_SURFACES, portal: registers.portal.surface.card }

describe("design-token color contrast (WCAG AA)", () => {
  it("primary content text meets AA on the app canvas", () => {
    for (const [name, hex] of Object.entries(colors.text)) {
      if (name === "invert") continue // white, only used on dark/accent surfaces
      const ratio = contrastRatio(hexToRgb(hex), hexToRgb(colors.surface.canvas))
      if (KNOWN_BELOW_AA_TEXT.has(name)) {
        // Tracked exemption — promote it (remove from the set) once the token
        // is darkened to meet AA.
        expect(ratio, `text.${name} is now AA-compliant; promote it`).toBeLessThan(AA_NORMAL)
      } else {
        expect(ratio, `text.${name} on canvas`).toBeGreaterThanOrEqual(AA_NORMAL)
      }
    }
  })

  it("button / inverted text meets AA on the accent surfaces", () => {
    for (const tone of ["base", "hover", "deep"] as const) {
      expect(
        contrastRatio(hexToRgb(colors.text.invert), hexToRgb(colors.accent[tone])),
        `invert on accent.${tone}`,
      ).toBeGreaterThanOrEqual(AA_NORMAL)
    }
  })

  it("11px badge text meets AA on its composited tint in every register", () => {
    const status = colors.status as typeof colors.status & { warnFg?: string }
    expect(status.warnFg, "status.warnFg must be separate from the tint color").toBeDefined()

    const badgePairs = {
      success: { foreground: status.successFg, tint: status.successBg },
      error: { foreground: status.errorFg, tint: status.errorBg },
      warn: { foreground: status.warnFg as string, tint: status.warnBg },
      info: { foreground: status.info, tint: null },
    }

    for (const [register, card] of Object.entries(STATUS_SURFACES)) {
      for (const [name, pair] of Object.entries(badgePairs)) {
        const background = pair.tint ? compositeOver(pair.tint, card) : hexToRgb(card)
        expect(
          contrastRatio(hexToRgb(pair.foreground), background),
          `status.${name} badge in ${register}`,
        ).toBeGreaterThanOrEqual(AA_NORMAL)
      }
    }
  })

  it("uses opaque focus and warm-neutral control boundaries at 3:1 on both cards", () => {
    const border = colors.border as typeof colors.border & { control?: string }
    expect(border.control, "border.control is required for interactive boundaries").toBeDefined()

    for (const [register, card] of Object.entries(CARD_SURFACES)) {
      expect(
        contrastRatio(hexToRgb(colors.border.focus), hexToRgb(card)),
        `border.focus in ${register}`,
      ).toBeGreaterThanOrEqual(NON_TEXT)
      expect(
        contrastRatio(hexToRgb(border.control as string), hexToRgb(card)),
        `border.control in ${register}`,
      ).toBeGreaterThanOrEqual(NON_TEXT)
    }
  })

  it("portal register text, terracotta accent, and control boundaries meet AA in both themes", () => {
    const { dark, ...light } = registers.portal
    for (const [theme, palette] of Object.entries({ light, dark })) {
      const { text, surface, border, accent } = palette
      for (const [surfaceName, background] of Object.entries({
        canvas: surface.canvas,
        card: surface.card,
      })) {
        const at = `${theme} ${surfaceName}`
        // `muted` is tertiary hint text and stays exempt, as in the workroom.
        for (const name of ["heading", "label", "body"] as const) {
          expect(contrastRatio(hexToRgb(text[name]), hexToRgb(background)), `text.${name} on ${at}`)
            .toBeGreaterThanOrEqual(AA_NORMAL)
        }
        expect(contrastRatio(hexToRgb(accent.base), hexToRgb(background)), `accent text on ${at}`)
          .toBeGreaterThanOrEqual(AA_NORMAL)
        expect(
          contrastRatio(hexToRgb(accent.base), compositeOver(accent.tint, background)),
          `accent text on accent.tint over ${at}`,
        ).toBeGreaterThanOrEqual(AA_NORMAL)
        expect(contrastRatio(hexToRgb(border.control), hexToRgb(background)), `border.control on ${at}`)
          .toBeGreaterThanOrEqual(NON_TEXT)
      }
      for (const tone of ["base", "hover", "deep"] as const) {
        expect(
          contrastRatio(hexToRgb(text.invert), hexToRgb(accent[tone])),
          `${theme} invert on accent.${tone}`,
        ).toBeGreaterThanOrEqual(AA_NORMAL)
      }
    }
  })

  it("portal categorical chart series meet non-text contrast on canvas and card in both themes", () => {
    const { dark, ...light } = registers.portal
    for (const [theme, palette] of Object.entries({ light, dark })) {
      for (const [surfaceName, background] of Object.entries({
        canvas: palette.surface.canvas,
        card: palette.surface.card,
      })) {
        for (const [index, series] of [...palette.chart.categorical, palette.chart.other].entries()) {
          expect(contrastRatio(hexToRgb(series), hexToRgb(background)), `${theme} series ${index} on ${surfaceName}`)
            .toBeGreaterThanOrEqual(NON_TEXT)
        }
      }
    }
  })

  it("pins opaque 2px focus sources and the text-input boundary token", () => {
    for (const relativePath of [
      "components/ui/button-variants.ts",
      "components/ui/definition-gloss.tsx",
      "components/ui/input.tsx",
    ]) {
      const source = readFileSync(appPath(relativePath), "utf8")
      expect(source, relativePath).toContain("focus-visible:outline-2")
      expect(source, relativePath).toContain("focus-visible:outline-offset-2")
      expect(source, relativePath).toContain("focus-visible:outline-[var(--color-accent)]")
      expect(source, relativePath).not.toMatch(/focus-visible:[^"\n]*\/30/)
    }

    const inputSource = readFileSync(appPath("components/ui/input.tsx"), "utf8")
    expect(inputSource).toContain("border-[var(--color-border-control)]")
  })

})
