import { type ComponentProps, type ReactNode } from "react"
import { CircleAlertIcon } from "lucide-react"

import { Button } from "@/components/ui/button"
import { Label } from "@/components/ui/label"
import { Spinner } from "@/components/ui/spinner"

// Form pieces shared by portal dialogs, auth cards and the staff form.

/** 40 px portal input (WS23 mock). */
export const portalInputClassName = "h-10 px-3 text-portal-body"

export function PortalField({
  label,
  htmlFor,
  children,
}: {
  label: ReactNode
  htmlFor: string
  children: ReactNode
}) {
  return (
    <div className="flex min-w-0 flex-col gap-1.5">
      <Label htmlFor={htmlFor} className="inline-flex gap-0 text-portal-small leading-[1.45] font-medium text-[var(--color-label)]">
        {label}
      </Label>
      {children}
    </div>
  )
}

/** Inline field error: icon plus text in the error colour. */
export function FieldError({ id, alert = false, children }: { id?: string; alert?: boolean; children: ReactNode }) {
  return (
    <span
      id={id}
      role={alert ? "alert" : undefined}
      className="flex items-center gap-1.5 text-portal-small text-[var(--color-ruby)]"
    >
      <CircleAlertIcon aria-hidden="true" className="size-3.5" />
      {children}
    </span>
  )
}

/** Submit button that shows the job-running state while `pending`. */
export function PendingButton({
  pending,
  children,
  ...props
}: ComponentProps<typeof Button> & { pending: boolean }) {
  return (
    <Button type="submit" disabled={pending} aria-busy={pending || undefined} {...props}>
      {pending ? <Spinner aria-hidden="true" /> : null}
      {children}
    </Button>
  )
}
