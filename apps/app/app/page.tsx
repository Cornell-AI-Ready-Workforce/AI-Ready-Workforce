import { Suspense } from "react"

import StudyFrontDoorEntry from "./study-front-door-entry"

export const instant = false
export const metadata = {
  title: "AI Fluency Assessment",
}

// External-panel front door (root `/`). The real work lives in
// `study-front-door-entry.tsx`. Under Cache Components a fully-postponed page
// (every byte behind `connection()`) prerenders an EMPTY shell, and the
// standalone server fails to resume it at `/` — the front door answered a
// bare 404. The Suspense boundary gives the prerender a real (blank,
// branded-canvas) shell and the exchange streams in behind it.
export default function StudyFrontDoorPage({
  searchParams,
}: {
  searchParams?: Promise<Record<string, string | string[] | undefined>>
}) {
  return (
    <Suspense
      fallback={
        <main
          data-page="study-front-door"
          className="min-h-screen bg-[var(--color-canvas)]"
        />
      }
    >
      <StudyFrontDoorEntry searchParams={searchParams} />
    </Suspense>
  )
}
