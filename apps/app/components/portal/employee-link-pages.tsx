import { type ReactNode } from "react"

import { DecisionMarker } from "@/components/portal/decision-marker"
import { Button } from "@/components/ui/button"

// Employee personal-link screens (WS23 round-3 mock): a 560 px column with
// the org mark, a 44 px title and one action or message.

function LinkPageLayout({ orgMark, alert = false, children }: { orgMark: string; alert?: boolean; children: ReactNode }) {
  return (
    <div className="flex min-h-dvh justify-center bg-[var(--color-canvas)] px-6 py-24 max-[760px]:px-4 max-[760px]:py-14">
      <div role={alert ? "alert" : undefined} className="flex w-[min(560px,100%)] flex-col items-start gap-7">
        <span
          aria-hidden="true"
          className="grid size-[72px] place-items-center rounded-[12px] border border-[var(--color-border-default)] bg-[var(--color-surface-sunken)] text-[18px] leading-none font-semibold text-[var(--color-label)]"
        >
          {orgMark}
        </span>
        {children}
      </div>
    </div>
  )
}

function LinkPageTitle({ children }: { children: ReactNode }) {
  return (
    <h1 className="m-0 flex flex-wrap items-center text-[44px] leading-[1.15] font-semibold tracking-[-1px] text-[var(--color-heading)] max-[760px]:text-[34px]">
      {children}
    </h1>
  )
}

export interface EmployeeStartPageProps {
  orgName: string
  /** Short org mark, e.g. "ACM". */
  orgMark: string
  /** The start route; a POST launches the session and redirects to it. */
  startAction: string
}

/** Personal-link landing: org name and Start. */
export function EmployeeStartPage({ orgName, orgMark, startAction }: EmployeeStartPageProps) {
  return (
    <LinkPageLayout orgMark={orgMark}>
      <LinkPageTitle>{orgName}</LinkPageTitle>
      <form method="post" action={startAction} className="flex items-center">
        <Button type="submit" variant="primary" size="portal-lg">
          Start
        </Button>
        <DecisionMarker tip="Open: what this link shows after the employee has completed (resume, done state, or invalid)." />
      </form>
    </LinkPageLayout>
  )
}

export interface EmployeeInvalidLinkPageProps {
  orgName: string
  orgMark: string
}

/** Personal link that is unknown, revoked, expired, closed or for another org host. */
export function EmployeeInvalidLinkPage({ orgName, orgMark }: EmployeeInvalidLinkPageProps) {
  return (
    <LinkPageLayout orgMark={orgMark} alert>
      <LinkPageTitle>
        This link is not valid
        <DecisionMarker tip="Open: whether employee links expire, and after how long." />
      </LinkPageTitle>
      <p className="m-0 text-[18px] text-[var(--color-label)]">Ask your {orgName} contact for a new link.</p>
    </LinkPageLayout>
  )
}
