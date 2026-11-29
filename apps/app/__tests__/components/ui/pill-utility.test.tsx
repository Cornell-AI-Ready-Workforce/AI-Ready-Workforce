import { readFileSync } from "node:fs"
import { createRequire } from "node:module"
import { dirname, resolve } from "node:path"

import { cleanup, render, screen } from "@testing-library/react"
import { compile } from "tailwindcss"
import { afterEach, expect, it } from "vitest"

import { TopBar } from "@/components/candidate/cowork/top-bar"
import { FeedbackChatChipRow } from "@/components/candidate/feedback-chat-chips"
import { Button } from "@/components/ui/button"

import { appPath } from "../../test-paths"

afterEach(cleanup)

// jsdom does no layout, so these tests check the cascade: which compiled rules
// select a rendered pill and which of them wins. The measured gaps come from a
// browser render (DESIGN.md §4).
async function cssFor(el: Element) {
  const classes = [el, ...el.querySelectorAll("[class]")].flatMap((node) => [...node.classList])
  const requireCss = createRequire(import.meta.url).resolve
  const { build } = await compile('@import "tailwindcss";\n@import "./corners.css";', {
    base: appPath("app"),
    loadStylesheet: async (id, base) => {
      const path = id.startsWith(".") ? resolve(base, id) : requireCss(`${id}/index.css`)
      return { path, base: dirname(path), content: readFileSync(path, "utf8") }
    },
  })
  return build(classes)
}

// Innermost blocks only: [selector, declarations], in source order.
function rulesIn(css: string) {
  return [...css.matchAll(/([^{};]+)\{([^{}]*)\}/g)]
    .map(([, selector, body]) => [selector.trim(), body] as const)
    .filter(([selector]) => !selector.startsWith("@") && !selector.includes("::"))
}

// Class, attribute and pseudo-class count; enough for the selectors compared here.
function specificity(selector: string) {
  const bare = selector.replace(/\\./g, "").replace(/\[[^\]]*\]/g, "[]")
  return (bare.match(/\.|\[\]|:(?!is\(|where\()/g) ?? []).length
}

async function rulesFor(el: Element) {
  return rulesIn(await cssFor(el))
}

function winner(el: Element, rules: ReturnType<typeof rulesIn>, property: string) {
  const hits = rules.filter(([selector, body]) => new RegExp(`(^|[;\\s])${property}:`).test(body) && el.matches(selector))
  return hits.reduce((best, hit) => (specificity(hit[0]) >= specificity(best[0]) ? hit : best))
}

it("wins over the Button size and radius utilities and keeps a candidate pill round", async () => {
  render(
    <div data-register="candidate">
      <Button variant="ghost" size="sm" className="pill">Ask about this</Button>
    </div>,
  )
  const chip = screen.getByRole("button", { name: "Ask about this" })
  const rules = await rulesFor(chip)

  for (const property of ["border-radius", "padding-inline", "padding-block", "gap"]) {
    expect(winner(chip, rules, property)[0]).toBe(".pill.pill")
  }
  // The formula: real half-height radius, π end compensation, optical gap.
  const base = winner(chip, rules, "border-radius")[1]
  expect(base).toContain("--pill-r: var(--pill-h, calc(var(--pill-py, 4px) + 0.5lh))")
  expect(base).toContain("--pill-edge: calc(var(--pill-r) * (1 - pi / 4))")
  expect(base).toContain("--pill-gap: max(var(--pill-py, 4px), var(--pill-px, 12px) - (1lh - 1cap) / 2)")
  expect(base).toContain("border-radius: calc(var(--pill-r) + var(--pill-out, 1px))")
  expect(winner(chip, rules, "corner-shape")[1]).toContain("corner-shape: round")
})

it("gives the timer's clock the concentric edge-icon padding and its digits the text-end padding", async () => {
  render(<TopBar project="" timeRemainingMinutes={30} workspaceMutable panelOpen onTogglePanel={() => {}} />)
  const timer = screen.getByText("30:00").parentElement!
  const rules = await rulesFor(timer)

  expect(winner(timer, rules, "padding-inline-start")).toEqual([
    '.pill.pill:has( > [data-icon="inline-start"])',
    expect.stringContaining("padding-inline-start: calc(var(--pill-py, 4px) + var(--pill-shift))"),
  ])
  expect(winner(timer, rules, "padding-inline")[1]).toContain("var(--pill-edge)")
  expect(rules.some(([selector]) => selector.includes(":has( > .pill:last-child)") && timer.matches(selector))).toBe(false)
})

it("applies the formula only where lh, cap, pi and :has() exist, so a real chip falls back to its plain classes", async () => {
  render(<FeedbackChatChipRow chips={["Ask about this"]} disabled={false} onSend={() => {}} />)
  const chip = screen.getByRole("button", { name: "Ask about this" })
  const css = await cssFor(chip)
  const guard = "@supports (width: 1cap) and (width: 1lh) and (width: calc(pi * 1px)) and selector(:has(*)) {"
  const start = css.indexOf(guard)
  expect(start).toBeGreaterThan(-1)
  let end = start + guard.length
  for (let depth = 1; depth > 0 && end < css.length; end++) depth += css[end] === "{" ? 1 : css[end] === "}" ? -1 : 0
  const outside = css.slice(0, start) + css.slice(end)

  expect(outside).not.toContain(".pill.pill")
  const fallback = rulesIn(outside)
  expect(winner(chip, fallback, "border-radius")[0]).toBe(".rounded-full")
  expect(winner(chip, fallback, "padding-inline")[0]).toBe(".px-3")
  expect(winner(chip, fallback, "padding-block")[0]).toBe(".py-1")
})
