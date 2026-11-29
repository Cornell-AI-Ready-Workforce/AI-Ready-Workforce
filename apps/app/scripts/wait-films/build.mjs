// Writes each wait film to public/wait-films/<film name>.svg.
// Run from apps/app: node scripts/wait-films/build.mjs
import { mkdirSync, writeFileSync } from "node:fs"
import { dirname, join } from "node:path"
import { fileURLToPath } from "node:url"

import { build as recoveryDay } from "./recovery-day/film.mjs"
import { build as acmeFinance } from "./acme-finance/film.mjs"
import { build as acmeHr } from "./acme-hr/film.mjs"

// The key is the film name; the wait card asks for the file by it.
export const films = { "recovery-day-v3": recoveryDay, "acme-finance": acmeFinance, "acme-hr": acmeHr }

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const out = join(dirname(fileURLToPath(import.meta.url)), "../../public/wait-films")
  mkdirSync(out, { recursive: true })
  for (const [name, build] of Object.entries(films)) {
    const svg = build()
    writeFileSync(join(out, `${name}.svg`), svg)
    console.log(`${name}.svg ${Buffer.byteLength(svg)} bytes`)
  }
}
