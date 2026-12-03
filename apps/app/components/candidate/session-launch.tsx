import Image from "next/image"

import { Button } from "@/components/ui/button"

// The assessment launch forms. The session launch page and the /tryout page
// render them, so a participant sees one start page whichever way they enter.
// Only the /tryout page passes `offer`; the ordinary session launch posts no fields.

function OfferField({ offer }: { offer: string | undefined }) {
  return offer === undefined ? null : <input type="hidden" name="offer" value={offer} />
}

export function ContinueAssessment({ action, offer }: { action: string; offer?: string }) {
  return (
    <main className="flex min-h-screen items-center justify-center bg-[var(--color-canvas)] px-6 py-12 text-[var(--color-heading)]">
      {/* L609: the launch view's paper sheet, narrower for the short content. */}
      <div className="flex w-full max-w-[520px] flex-col gap-7 rounded-[var(--radius-sheet)] border border-[var(--color-border-default)] bg-[var(--color-surface-card)] px-8 py-10 sm:px-12 sm:py-12">
        <h1 className="text-[36px] font-medium leading-[1.2] tracking-[-0.02em] text-[var(--color-heading)]">
          Welcome back
        </h1>
        <form action={action} method="post">
          <OfferField offer={offer} />
          <Button type="submit" variant="primary" size="lg" className="h-12 w-full rounded-[var(--radius-box)]">
            Continue your assessment
          </Button>
        </form>
      </div>
    </main>
  )
}

// A run with no time limit gets no time-limit sentence (L173). A caller that
// knows neither the limit nor the task count passes null and false (L217).
export function BeginAssessment({
  action,
  timeLimitMinutes,
  secondTask,
  offer,
}: {
  action: string
  timeLimitMinutes: number | null
  secondTask: boolean
  offer?: string
}) {
  const timeLimitSentence = timeLimitMinutes === null
    ? null
    : `You have up to ${timeLimitMinutes} minutes to work on the task. The clock starts once you begin. `
  return (
    <main className="min-h-screen bg-[var(--color-canvas)] px-6 pt-14 pb-12 text-[var(--color-heading)]">
      {/* L609: one paper sheet holds the whole column. */}
      <div className="mx-auto flex w-full max-w-[760px] flex-col gap-7 rounded-[var(--radius-sheet)] border border-[var(--color-border-default)] bg-[var(--color-surface-card)] px-8 py-10 sm:px-16 sm:pt-14 sm:pb-12">
        <div className="flex items-stretch gap-5">
          <Image
            src="/brand/logo.png"
            width={86}
            height={86}
            alt=""
            aria-hidden="true"
            unoptimized
            className="h-[86px] w-[86px] shrink-0 object-contain"
          />
          <h1 className="self-center text-balance text-[36px] font-medium leading-[1.2] tracking-[-0.02em] text-[var(--color-heading)]">
            Cornell AI-Ready Workforce Initiative Simulation Center
          </h1>
        </div>

        <div className="flex flex-col gap-3 text-[17px] leading-[1.65] text-[var(--color-label)]">
          <p>
            In the following simulation, you will step into a role and work through a realistic task inside a workspace that looks like a common AI tool (e.g., Claude, ChatGPT). You will receive a scenario, a set of source materials, and a deliverable or final work product to complete. Everything you need is provided here in the simulation center, so you should not consult outside sources and you do not need prior background.
          </p>
          <p>
            Carefully read the task description on the next page and use your best judgement on how to work through the task. You can read the source materials and produce the requested output directly in your workspace. You will have access to an AI assistant within the workspace which you should use to help you with the task.
          </p>
          <p>The AI Assistant reads only the sources you attach. Use + or drag a file from Files.</p>
          <p>
            {timeLimitSentence}
            Once you are done or the time is up, you may receive feedback as described below, or a reflection opportunity.
            {secondTask ? " Then, you receive another similar task to complete to give you an opportunity to improve." : null}
          </p>
        </div>

        <div className="flex flex-col gap-3 border-t border-[var(--color-border-default)] pt-7 text-[17px] leading-[1.65] text-[var(--color-label)]">
          <p>
            Feedback covers the quality of your deliverable and how you work with the AI assistant. We evaluate this using the 4D AI-fluency framework, which covers the following skills related to working with AI:
          </p>
          <p><strong className="font-semibold text-[var(--color-heading)]">Delegation:</strong> Decide wisely what to ask AI to do, what to do yourself, and when to take back control.</p>
          <p><strong className="font-semibold text-[var(--color-heading)]">Description:</strong> Give the AI clear context, goals, constraints, and feedback so it can help effectively.</p>
          <p><strong className="font-semibold text-[var(--color-heading)]">Discernment:</strong> Critically judge whether the AI’s responses are accurate, useful, and appropriate for the task.</p>
          <p><strong className="font-semibold text-[var(--color-heading)]">Diligence:</strong> Verify, refine, and improve the AI’s work rather than accepting it at face value.</p>
        </div>

        <form method="post" action={action}>
          <OfferField offer={offer} />
          <Button type="submit" variant="primary" size="lg" className="h-12 w-full rounded-[var(--radius-box)]">
            Begin the task
          </Button>
        </form>
      </div>
    </main>
  )
}
