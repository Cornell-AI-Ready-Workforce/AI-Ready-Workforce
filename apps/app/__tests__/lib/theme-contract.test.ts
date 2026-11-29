import { readFileSync } from "node:fs"
import { describe, expect, it } from "vitest"

import { appPath } from "../test-paths"

describe("theme contract", () => {
  it("keeps the candidate register scoped beneath both theme modes", () => {
    const css = readFileSync(appPath("app/globals.css"), "utf8")
    const candidateLayout = readFileSync(appPath("app/(candidate)/layout.tsx"), "utf8")

    expect(css).toContain('[data-register="candidate"]')
    expect(css).toContain('.dark [data-register="candidate"]')
    expect(candidateLayout).toContain('data-register="candidate"')

    // :root:has() puts the values on :root, where the @theme bridge
    // (--radius-*, --color-*) resolves its var() references.
    const candidateLight = css.split(':root:has([data-register="candidate"]) {')[1]?.split("}")[0] ?? ""
    const candidateDark = css.split(':root.dark:has([data-register="candidate"]) {')[1]?.split("}")[0] ?? ""
    expect(candidateLight).toContain("--aiw-radius-control:")
    for (const statusToken of ["--aiw-success", "--aiw-ruby", "--aiw-warn"]) {
      expect(candidateLight).not.toContain(statusToken)
      expect(candidateDark).not.toContain(statusToken)
    }

    // As in the portal register, the light block outranks `.dark` on the root.
    const colourVars = [...candidateLight.matchAll(/(--[\w-]+):[^;]*(?:#|rgba\()/g)].map((m) => m[1])
    expect(colourVars.length).toBeGreaterThan(0)
    for (const name of colourVars) {
      expect(candidateDark, `${name} missing from the dark candidate block`).toContain(`${name}:`)
    }
  })

  it("scopes the portal register to the operator and employer groups beneath both theme modes", () => {
    const css = readFileSync(appPath("app/globals.css"), "utf8")
    for (const layout of ["app/(operator)/layout.tsx", "app/(employer)/layout.tsx"]) {
      expect(readFileSync(appPath(layout), "utf8"), layout).toContain('data-register="portal"')
    }

    const portalLight = css.split(':root:has([data-register="portal"]) {')[1]?.split("}")[0] ?? ""
    const portalDark = css.split(':root.dark:has([data-register="portal"]) {')[1]?.split("}")[0] ?? ""
    expect(portalLight).toContain("--aiw-accent:")
    for (const statusToken of ["--aiw-success", "--aiw-ruby", "--aiw-warn"]) {
      expect(portalLight).not.toContain(statusToken)
      expect(portalDark).not.toContain(statusToken)
    }

    // The light block outranks `.dark` on the root, so a colour it sets and the
    // dark block does not would leak its light value into dark mode.
    const colourVars = [...portalLight.matchAll(/(--[\w-]+):[^;]*(?:#|rgba\()/g)].map((m) => m[1])
    expect(colourVars.length).toBeGreaterThan(0)
    for (const name of colourVars) {
      expect(portalDark, `${name} missing from the dark portal block`).toContain(`${name}:`)
    }
  })
})
