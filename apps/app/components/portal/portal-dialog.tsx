"use client"

import { createContext, type FormEvent, type ReactNode, use } from "react"
import { XIcon } from "lucide-react"

import { Button } from "@/components/ui/button"
import { Dialog, DialogClose, DialogContent, DialogTitle } from "@/components/ui/dialog"

// The dialog's lock, so Cancel in a caller's footer is disabled whenever the
// dialog refuses to close, without each caller passing the lock a second time.
const PortalDialogLockedContext = createContext(false)

/**
 * Portal dialog (WS23 mock): 580 px wide and top-aligned, capped at the
 * viewport height (the body scrolls between a fixed head and footer). While `locked` (a
 * running job), Esc and the backdrop do nothing. Content unmounts on close, so
 * form state kept in a child resets each time the dialog opens.
 */
export function PortalDialog({
  open,
  onOpenChange,
  locked = false,
  children,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
  locked?: boolean
  children: ReactNode
}) {
  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        if (!locked) onOpenChange(next)
      }}
    >
      <DialogContent
        showCloseButton={false}
        className="top-14 flex max-h-[calc(100dvh-7rem)] max-w-[calc(100%-2rem)] translate-y-0 flex-col gap-0 p-0 shadow-[var(--shadow-ambient)] sm:max-w-[580px] max-[760px]:top-6 max-[760px]:max-h-[calc(100dvh-3rem)]"
      >
        <PortalDialogLockedContext value={locked}>{children}</PortalDialogLockedContext>
      </DialogContent>
    </Dialog>
  )
}

/** Titled head with a close button, a body with 18 px gaps (omitted without children) and a right-aligned footer. */
export function PortalDialogForm({
  title,
  locked = false,
  onSubmit,
  footer,
  children,
}: {
  title: ReactNode
  locked?: boolean
  onSubmit: () => void
  footer: ReactNode
  children?: ReactNode
}) {
  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!locked) onSubmit()
  }

  return (
    <form noValidate onSubmit={handleSubmit} className="flex min-h-0 flex-col">
      <div className="flex shrink-0 items-center justify-between gap-3 border-b border-[var(--color-border-default)] px-5 py-4 max-[760px]:px-4">
        <DialogTitle className="m-0 inline-flex items-center text-portal-h2 text-[var(--color-heading)]">{title}</DialogTitle>
        <DialogClose
          disabled={locked}
          render={<Button variant="quiet" size="portal" className="px-1.5" aria-label="Close" />}
        >
          <XIcon aria-hidden="true" />
        </DialogClose>
      </div>
      {children ? (
        <div className="flex min-h-0 flex-col gap-[18px] overflow-y-auto border-b border-[var(--color-border-default)] p-5 max-[760px]:px-4">
          {children}
        </div>
      ) : null}
      <div className="flex shrink-0 flex-wrap items-center justify-end gap-2 px-5 py-3.5 max-[760px]:px-4">
        {footer}
      </div>
    </form>
  )
}

/** Cancel button that closes the dialog; disabled while the dialog is locked. */
export function DialogCancelButton() {
  const locked = use(PortalDialogLockedContext)
  return <DialogClose disabled={locked} render={<Button variant="neutral" size="portal" />}>Cancel</DialogClose>
}
