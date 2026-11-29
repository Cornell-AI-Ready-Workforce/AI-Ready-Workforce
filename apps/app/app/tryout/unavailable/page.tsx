import { Suspense } from "react"

import { FrontDoorNotice, REASON_COPY } from "@/components/candidate/front-door-notice"
import type { FrontDoorReason } from "@/lib/aiw/front-door"

export const metadata = {
  title: "AI Fluency Assessment",
}

type PageProps = {
  searchParams: Promise<Record<string, string | string[] | undefined>>
}

async function UnavailableNotice({ searchParams }: PageProps) {
  const { reason } = await searchParams
  const allowedReason = typeof reason === "string" && Object.hasOwn(REASON_COPY, reason)
    ? reason as FrontDoorReason
    : "unavailable"
  return <FrontDoorNotice heading={REASON_COPY[allowedReason].heading} />
}

export default function TryoutUnavailablePage({ searchParams }: PageProps) {
  return (
    <Suspense fallback={<main className="min-h-screen bg-[var(--color-canvas)]" />}>
      <UnavailableNotice searchParams={searchParams} />
    </Suspense>
  )
}
