import { readFileSync } from "node:fs"
import { createRequire } from "node:module"

import { cleanup, fireEvent, render, screen } from "@testing-library/react"
import { compile } from "tailwindcss"
import { afterEach, expect, it } from "vitest"

import { TableScroll } from "@/components/candidate/cowork/table-scroll"

import { appPath } from "../../test-paths"

afterEach(cleanup)

it("moves an overflowing table with buttons, range and keyboard and hides controls when it fits", () => {
  render(<TableScroll><table><tbody><tr><td>West</td><td>119311</td></tr></tbody></table></TableScroll>)
  const viewport = screen.getByRole("region", { name: "Scrollable table" })
  Object.defineProperties(viewport, { scrollWidth: { value: 1000, configurable: true }, clientWidth: { value: 400 } })
  fireEvent.scroll(viewport)
  expect(screen.getByRole("button", { name: "Scroll table left" })).toBeDisabled()
  fireEvent.click(screen.getByRole("button", { name: "Scroll table right" }))
  expect(viewport.scrollLeft).toBe(240)
  fireEvent.keyDown(viewport, { key: "ArrowLeft" })
  expect(viewport.scrollLeft).toBe(160)
  fireEvent.change(screen.getByRole("slider", { name: "Horizontal table position" }), { target: { value: "600" } })
  expect(viewport.scrollLeft).toBe(600)
  expect(screen.getByRole("button", { name: "Scroll table right" })).toBeDisabled()
  Object.defineProperty(viewport, "scrollWidth", { value: 400 })
  viewport.scrollLeft = 0
  fireEvent.scroll(viewport)
  expect(screen.queryByRole("slider")).toBeNull()
  expect(screen.getByText("119311")).toBeInTheDocument()
})

it("draws no browser scroll bar in the table region, so the Columns row is the one control (L597)", async () => {
  render(<TableScroll><table><tbody><tr><td>West</td></tr></tbody></table></TableScroll>)
  const region = screen.getByRole("region", { name: "Scrollable table" })
  const resolve = createRequire(import.meta.url).resolve
  const { build } = await compile('@import "tailwindcss/utilities";', {
    loadStylesheet: async (_id, base) => {
      const path = resolve("tailwindcss/utilities.css")
      return { path, base, content: readFileSync(path, "utf8") }
    },
  })
  const css = build([...region.classList])
  expect(css).toMatch(/\{\s*scrollbar-width: none;\s*\}/)
  expect(css).toMatch(/::-webkit-scrollbar \{\s*display: none;\s*\}/)
  const globals = readFileSync(appPath("app/globals.css"), "utf8")
  expect(globals.match(/\n\.workspace-table-scroll \{([^}]*)\}/)?.[1]).not.toContain("scrollbar")
})
