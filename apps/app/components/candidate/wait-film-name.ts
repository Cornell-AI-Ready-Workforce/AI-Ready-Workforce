import "server-only"

import { waitFilmUrl } from "@/components/candidate/wait-film-urls"

const ALIASES_VARIABLE = "AIW_WAIT_FILM_ALIASES"

// A stored scenario slug that is not a film name gets its film from this
// server-only variable: a JSON object of stored scenario slug to film name,
// set by deploy configuration. Unset or empty means no aliases. The value is
// read on each call and never sent to the browser.
function readAliases(): Record<string, string> {
  const raw = process.env[ALIASES_VARIABLE]
  if (raw === undefined || raw === "") return {}
  let parsed: unknown
  try {
    parsed = JSON.parse(raw)
  } catch {
    throw new Error(`${ALIASES_VARIABLE} is not valid JSON. Set it to a JSON object of scenario slug to film name, or unset it.`)
  }
  if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) {
    throw new Error(`${ALIASES_VARIABLE} is not a JSON object. Set it to a JSON object of scenario slug to film name, or unset it.`)
  }
  for (const [slug, film] of Object.entries(parsed)) {
    if (typeof film !== "string" || waitFilmUrl(film) === null) {
      throw new Error(`${ALIASES_VARIABLE} maps "${slug}" to ${JSON.stringify(film)}, which is not a wait film name.`)
    }
  }
  return parsed as Record<string, string>
}

// The wait card's film name for a scenario slug (L711-L713). A slug that is a
// film name maps to itself; another slug maps through the alias variable; no
// match is no film (null). Undefined (the slug is not known in this read)
// stays undefined, so the wait keeps the last known film.
export function waitFilmName(scenarioSlug: string | null | undefined): string | null | undefined {
  if (scenarioSlug === undefined || scenarioSlug === null) return scenarioSlug
  const aliases = readAliases()
  if (waitFilmUrl(scenarioSlug) !== null) return scenarioSlug
  return Object.hasOwn(aliases, scenarioSlug) ? aliases[scenarioSlug] : null
}
