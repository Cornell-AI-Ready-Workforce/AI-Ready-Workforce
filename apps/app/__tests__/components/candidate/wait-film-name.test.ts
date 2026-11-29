import { afterEach, describe, expect, it, vi } from "vitest"

import { waitFilmName } from "@/components/candidate/wait-film-name"

const VARIABLE = "AIW_WAIT_FILM_ALIASES"

describe("waitFilmName", () => {
  afterEach(() => {
    vi.unstubAllEnvs()
  })

  it.each(["acme-hr", "acme-finance", "recovery-day-v3"])("maps the film name %s to itself, with or without aliases", (slug) => {
    vi.stubEnv(VARIABLE, undefined)
    expect(waitFilmName(slug)).toBe(slug)
    vi.stubEnv(VARIABLE, '{"stored-hr": "acme-finance"}')
    expect(waitFilmName(slug)).toBe(slug)
  })

  it("maps a stored slug to the film its alias names", () => {
    vi.stubEnv(VARIABLE, '{"stored-hr": "acme-hr", "stored-finance": "acme-finance"}')
    expect(waitFilmName("stored-hr")).toBe("acme-hr")
    expect(waitFilmName("stored-finance")).toBe("acme-finance")
  })

  it.each([
    ["unset", undefined],
    ["empty", ""],
    ["without the slug", '{"stored-hr": "acme-hr"}'],
  ])("gives no film for a slug with no match when the variable is %s", (_name, value) => {
    vi.stubEnv(VARIABLE, value)
    for (const slug of ["stored-finance", "ACME-HR", "constructor", "__proto__", "../acme-hr"]) {
      expect(waitFilmName(slug)).toBeNull()
    }
  })

  it("passes null and undefined through", () => {
    vi.stubEnv(VARIABLE, '{"stored-hr": "acme-hr"}')
    expect(waitFilmName(null)).toBeNull()
    expect(waitFilmName(undefined)).toBeUndefined()
  })

  it.each([
    ["not JSON", "{stored-hr: acme-hr}", `${VARIABLE} is not valid JSON.`],
    ["a JSON array", '["acme-hr"]', `${VARIABLE} is not a JSON object.`],
    ["a JSON string", '"acme-hr"', `${VARIABLE} is not a JSON object.`],
    ["JSON null", "null", `${VARIABLE} is not a JSON object.`],
    ["an unknown film", '{"stored-hr": "acme-legal"}', `${VARIABLE} maps "stored-hr" to "acme-legal", which is not a wait film name.`],
    ["a film that is not a string", '{"stored-hr": 1}', `${VARIABLE} maps "stored-hr" to 1, which is not a wait film name.`],
  ])("fails with a message that names the variable when it is %s, for any slug", (_name, value, message) => {
    vi.stubEnv(VARIABLE, value)
    for (const slug of ["stored-hr", "acme-hr"]) {
      expect(() => waitFilmName(slug)).toThrow(message)
    }
  })
})
