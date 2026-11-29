import type { Ref } from "react"

import { Button } from "@/components/ui/button"

import { WORKSPACE_BACKEND_UNAVAILABLE_MESSAGE } from "./cowork-workspace-backend"

export function CoworkWorkspaceBlocked({
  ref,
  briefError,
  loadError,
  onRetry,
  retrying,
}: {
  ref?: Ref<HTMLDivElement>
  briefError: { reason: "missing" | "malformed" } | null
  loadError: string | null
  onRetry?: () => void
  retrying?: boolean
}) {
  const heading = briefError ? "This task brief couldn’t be loaded" : "We couldn’t open your workspace"
  const detail = briefError
    ? "Reload the page; if it keeps happening, contact your administrator."
    : loadError === WORKSPACE_BACKEND_UNAVAILABLE_MESSAGE
      ? "Workspace backend unavailable."
      : `Workspace backend unavailable: ${loadError}`
  return (
    <div ref={ref} data-testid="cowork-workspace-blocked" className="flex h-screen w-full items-center justify-center bg-[var(--color-canvas)] p-6">
      <div role="alert" className="max-w-md rounded-[var(--radius-card)] border border-[var(--color-ruby-bd)] bg-[var(--color-ruby-bg)] px-5 py-4 text-center">
        <h1 className="text-[17px] font-semibold leading-[1.3] text-[var(--color-heading)]">{heading}</h1>
        <p className="mt-2 text-[15px] leading-[1.5] text-[var(--color-body)]">{detail}</p>
        {onRetry ? (
          <Button type="button" variant="dark" disabled={retrying} onClick={onRetry} className="mt-3">
            {retrying ? "Retrying…" : "Retry"}
          </Button>
        ) : null}
      </div>
    </div>
  )
}
