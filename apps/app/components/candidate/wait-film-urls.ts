// The transfer study uses one film across both arms, outside the score wait.
export const STUDY_EXIT_FILM_URL = "/wait-films/recovery-day-study-exit.svg"

// L711-L713: the wait films, by film name. A score wait film
// URL comes from it, never from a server value. The server turns a stored
// scenario slug into a film name (wait-film-name.ts). Each film is a
// static SVG under public/wait-films/, written by the generator in
// scripts/wait-films/; DESIGN.md (Moves report) has its contract.
const WAIT_FILM_URLS: ReadonlyMap<string, string> = new Map([
  ["acme-hr", "/wait-films/acme-hr.svg"],
  ["acme-finance", "/wait-films/acme-finance.svg"],
  ["recovery-day-v3", "/wait-films/recovery-day-v3.svg"],
])

export function waitFilmUrl(filmName: string | null): string | null {
  return filmName === null ? null : (WAIT_FILM_URLS.get(filmName) ?? null)
}
