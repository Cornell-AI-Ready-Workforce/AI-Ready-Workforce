"use client"

import { Suspense, use, useState } from "react"
import { PauseIcon, PlayIcon } from "lucide-react"

import type { SelfAssessmentWait } from "@/components/candidate/self-assessment-form"
import { waitFilmUrl } from "@/components/candidate/wait-film-urls"
import { Button } from "@/components/ui/button"
import { useHydrated } from "@/hooks/use-hydrated"
import { cn } from "@/lib/utils"

// One read per film per page load, shared by every render, so the polls never
// fetch it again. A failed read stays failed until a reload: the card shows
// without the film and the console gets one error.
const filmMarkup = new Map<string, Promise<string | null>>()

function loadFilmMarkup(url: string): Promise<string | null> {
  let markup = filmMarkup.get(url)
  if (!markup) {
    markup = fetch(url)
      .then((response) => {
        const type = response.headers.get("content-type") ?? ""
        if (!response.ok || !type.startsWith("image/svg+xml")) {
          throw new Error(`HTTP ${response.status}, content type "${type}"`)
        }
        return response.text()
      })
      .catch((error: unknown) => {
        console.error(`The wait film ${url} did not load.`, error)
        return null
      })
    filmMarkup.set(url, markup)
  }
  return markup
}

// The 12 px candidate box corners of the approved mock-up (L711).
const FRAME_CLASS = "aspect-[608/342] overflow-hidden rounded-[var(--radius-box)] bg-[var(--color-surface-subtle)]"

// The film's own style pauses every animation under an ancestor with the class
// `wf-paused`, so the film stops in place and continues from the same frame.
// The film moves only without reduced motion, so the control shows only then.
function WaitFilmFrame({ markup }: { markup: Promise<string | null> }) {
  const svg = use(markup)
  const [paused, setPaused] = useState(false)
  if (svg === null) return null
  return (
    <div data-testid="wait-film" className={cn("relative", paused && "wf-paused")}>
      {/* The markup is our own static file from WAIT_FILM_URLS (wait-film-urls.ts): no script, no external reference. */}
      <div aria-hidden="true" className={FRAME_CLASS} dangerouslySetInnerHTML={{ __html: svg }} />
      <Button
        type="button"
        variant="neutral"
        size="icon-xs"
        aria-label={paused ? "Play animation" : "Pause animation"}
        onClick={() => setPaused(!paused)}
        className="absolute right-1.5 top-1.5 size-7 motion-reduce:hidden"
      >
        {paused ? <PlayIcon aria-hidden="true" /> : <PauseIcon aria-hidden="true" />}
      </Button>
    </div>
  )
}

// The film is decoration. It sits in the wait card's status region, so its
// wrapper turns live announcements off and the drawing is hidden from assistive
// technology. The server and the hydration render draw only the empty frame,
// so the file is read in the browser alone. A failed read leaves the wrapper
// empty, and an empty wrapper takes no space in the card.
export function WaitFilmSlot({ url }: { url: string }) {
  const hydrated = useHydrated()
  const placeholder = <div aria-hidden="true" className={FRAME_CLASS} />
  return (
    <div aria-live="off" className="empty:hidden">
      {hydrated ? (
        <Suspense fallback={placeholder}>
          <WaitFilmFrame markup={loadFilmMarkup(url)} />
        </Suspense>
      ) : (
        placeholder
      )}
    </div>
  )
}

// The wait card's film, rendered in the card's not-timed-out branch. It shows
// only while the card waits with no question open: the self-assessment is
// saved or was not read. Every other card, and a scenario with no film, gets
// nothing, so the card renders as it does without a film.
export function WaitFilm({
  filmName,
  selfAssessment,
}: {
  filmName: string | null
  selfAssessment: SelfAssessmentWait
}) {
  const url = waitFilmUrl(filmName)
  if (url === null || (selfAssessment !== "saved" && selfAssessment !== null)) return null
  return <WaitFilmSlot url={url} />
}
