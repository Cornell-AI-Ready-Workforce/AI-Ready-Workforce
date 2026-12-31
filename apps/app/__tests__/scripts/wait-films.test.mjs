import { readFileSync } from "node:fs"
import { dirname, join } from "node:path"
import { fileURLToPath } from "node:url"

import { describe, expect, it } from "vitest"

import { films } from "../../scripts/wait-films/build.mjs"

const appDir = join(dirname(fileURLToPath(import.meta.url)), "../..")
const filmsDir = join(appDir, "public/wait-films")

it("has one film for each film name the wait card knows, and no other", () => {
  const card = readFileSync(join(appDir, "components/candidate/wait-film-urls.ts"), "utf8")
  const entries = [...card.matchAll(/\["([^"]+)", "\/wait-films\/([^"]+)\.svg"\]/g)]
  expect(entries.map((m) => m[1]).toSorted()).toEqual(Object.keys(films).toSorted())
  expect(entries.filter((m) => m[1] !== m[2])).toEqual([])
})

describe.each(Object.entries(films))("generated wait film %s", (name, build) => {
  const svg = build()

  it("is the file the wait card serves", () => {
    // A stale file means the generator changed: run `node scripts/wait-films/build.mjs`.
    expect(readFileSync(join(filmsDir, `${name}.svg`), "utf8")).toBe(svg)
  })

  it("builds the same film twice", () => {
    expect(build()).toBe(svg)
  })
})

// The study film is drawn directly in SVG. It follows the same playback and isolation rules.
describe.each([...Object.keys(films), "recovery-day-study-exit"])("wait film %s", (name) => {
  const svg = readFileSync(join(filmsDir, `${name}.svg`), "utf8")

  it("is one standalone SVG with the film root", () => {
    expect(svg.startsWith('<svg xmlns="http://www.w3.org/2000/svg" class="wf" viewBox="0 0 608 342" aria-hidden="true"')).toBe(true)
    expect(svg.match(/<svg/g)).toHaveLength(1)
    expect(svg.match(/<style>/g)).toHaveLength(1)
  })

  it("fills the width of its frame", () => {
    expect(svg).toContain(".wf{display:block;width:100%;height:auto}")
  })

  it("pauses under wf-paused and stands still under reduced motion", () => {
    expect(svg).toContain(".wf-paused .wf *{animation-play-state:paused}")
    expect(svg).toContain("@media (prefers-reduced-motion:reduce){.wf *{animation:none!important}}")
  })

  it("runs no script and loads nothing", () => {
    expect(svg).not.toMatch(/<script|<foreignObject|<animate|<set |<image|<use|@import|href=|url\((?!#wf-)/)
  })

  it("keeps every class, id and keyframes name under the wf prefix", () => {
    const names = [
      ...[...svg.matchAll(/class="([^"]*)"/g)].flatMap((m) => m[1].split(/\s+/).filter(Boolean)),
      ...[...svg.matchAll(/ id="([^"]*)"/g)].map((m) => m[1]),
      ...[...svg.matchAll(/@keyframes ([\w-]+)/g)].map((m) => m[1]),
    ]
    expect(names.filter((name) => name !== "wf" && !name.startsWith("wf-"))).toEqual([])
  })
})
