import { Suspense } from "react"

import CandidateLayout from "@/app/(candidate)/layout"
import { BeginAssessment, ContinueAssessment } from "@/components/candidate/session-launch"
import { readTryoutLaunch } from "@/lib/aiw/tryout-launch"

export const instant = false

const START_ACTION = "/tryout/start"

// /tryout sits outside the (candidate) route group, so it renders that group's
// layout itself: the launch forms keep the candidate fonts and radii (L609).
// readTryoutLaunch() redirects operational errors itself.
async function TryoutLaunch() {
  const launch = await readTryoutLaunch()
  return (
    <CandidateLayout>
      {launch.mode === "continue" ? (
        <ContinueAssessment action={START_ACTION} offer={launch.offer} />
      ) : (
        <BeginAssessment
          action={START_ACTION}
          timeLimitMinutes={launch.timeLimitMinutes}
          secondTask={launch.secondTask}
          offer={launch.offer}
        />
      )}
    </CandidateLayout>
  )
}

// The Suspense boundary gives the static /tryout prerender a real shell; the
// request-time read streams in behind it (see app/page.tsx).
export default function TryoutPage() {
  return (
    <Suspense fallback={<main className="min-h-screen bg-[var(--color-canvas)]" />}>
      <TryoutLaunch />
    </Suspense>
  )
}
