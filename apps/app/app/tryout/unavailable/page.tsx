import { Suspense } from "react"

import { FrontDoorNotice, REASON_COPY } from "@/components/candidate/front-door-notice"
import type { FrontDoorReason } from "@/lib/aiw/front-door"

export const metadata = {
  title: "AI Fluency Assessment",
}

// Owner's pick (L767): only an unknown or unset scenario key, which the shared
// host sends here, links back to the library at /tryout.
const LIBRARY_LINK = { href: "/tryout", label: "See all scenarios" }

type PageProps = {
  searchParams: Promise<Record<string, string | string[] | undefined>>
}

async function UnavailableNotice({ searchParams }: PageProps) {
  const { reason } = await searchParams
  const allowedReason = typeof reason === "string" && Object.hasOwn(REASON_COPY, reason)
    ? reason as FrontDoorReason
    : "unavailable"
  const link = allowedReason === "scenario_unavailable" ? LIBRARY_LINK : undefined
  return <FrontDoorNotice heading={REASON_COPY[allowedReason].heading} link={link} />
}

export default function TryoutUnavailablePage({ searchParams }: PageProps) {
  return (
    <Suspense fallback={<main className="min-h-screen bg-[var(--color-canvas)]" />}>
      <UnavailableNotice searchParams={searchParams} />
    </Suspense>
  )
}
