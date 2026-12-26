import Link from "next/link"
import { type ComponentProps, type ReactNode } from "react"
import { ChevronLeftIcon, LockIcon } from "lucide-react"

import { cn } from "@/lib/utils"

// Layout pieces shared by the operator and employer portal screens (WS23
// round-3 mock). Sizes follow the mock: 44 / 36 px page padding, 48 px
// section gap, 16 / 24 / 36 px below 760 px.

export function PortalPage({ children }: { children: ReactNode }) {
  return (
    <div className="flex max-w-[1320px] flex-col gap-12 px-[44px] py-9 max-[760px]:gap-9 max-[760px]:px-4 max-[760px]:py-6">
      {children}
    </div>
  )
}

export function PageHead({ children }: { children: ReactNode }) {
  return <div className="flex flex-wrap items-start justify-between gap-x-4 gap-y-3">{children}</div>
}

export function PageHeadGroup({ children }: { children: ReactNode }) {
  return <div className="flex min-w-0 flex-wrap items-center gap-2.5">{children}</div>
}

export function PageTitle({ children }: { children: ReactNode }) {
  return (
    <h1 className="m-0 inline-flex flex-wrap items-center text-portal-h1 [overflow-wrap:anywhere] text-[var(--color-heading)] max-[760px]:text-[30px]">
      {children}
    </h1>
  )
}

export function SectionTitle({ id, children }: { id?: string; children: ReactNode }) {
  return (
    <h2 id={id} className="m-0 inline-flex items-center text-portal-h2 text-[var(--color-heading)]">
      {children}
    </h2>
  )
}

export function PortalSection({ labelledBy, className, ...props }: ComponentProps<"section"> & { labelledBy: string }) {
  return <section aria-labelledby={labelledBy} className={cn("flex flex-col gap-3.5", className)} {...props} />
}

export function SectionHead({ className, children }: { className?: string; children: ReactNode }) {
  return <div className={cn("flex flex-wrap items-center justify-between gap-2.5", className)}>{children}</div>
}

/** Content block separated by a 1 px top rule (no card border in this register). */
export function RuledBlock({ padded = false, children }: { padded?: boolean; children: ReactNode }) {
  return <div className={cn("border-t border-[var(--color-border-default)]", padded && "pt-4")}>{children}</div>
}

export function BackLink({ href, children }: { href: string; children: ReactNode }) {
  return (
    <Link
      href={href}
      className="inline-flex items-center gap-1 self-start text-portal-small text-[var(--color-body)] hover:text-[var(--color-heading)]"
    >
      <ChevronLeftIcon aria-hidden="true" className="size-4" />
      {children}
    </Link>
  )
}

export function DefinitionList({
  items,
  className,
}: {
  items: { term: string; detail: ReactNode; mono?: boolean }[]
  className?: string
}) {
  return (
    <dl className={cn("m-0 grid grid-cols-[repeat(auto-fit,minmax(200px,1fr))] gap-x-6 gap-y-4", className)}>
      {items.map((item) => (
        <div key={item.term} className="min-w-0">
          <dt className="mb-1 flex items-center text-portal-label text-[var(--color-body)] uppercase">{item.term}</dt>
          <dd
            className={cn(
              "m-0 leading-6 [overflow-wrap:anywhere] text-[var(--color-heading)]",
              item.mono && "font-mono text-[15px]",
            )}
          >
            {item.detail}
          </dd>
        </div>
      ))}
    </dl>
  )
}

/** A complete email address that breaks before the "@" when it does not fit on one line. */
export function EmailText({ email }: { email: string }) {
  const at = email.lastIndexOf("@")
  if (at < 1) return email
  return (
    <>
      {email.slice(0, at)}
      <wbr />
      {email.slice(at)}
    </>
  )
}

/** Name cell link (org, scenario) in portal tables. */
export function NameLink({ href, quiet = false, children }: { href: string; quiet?: boolean; children: ReactNode }) {
  return (
    <Link
      href={href}
      className={cn(
        "text-left text-[var(--color-heading)] underline-offset-[3px] hover:text-[var(--color-accent)] hover:underline",
        quiet ? "font-normal" : "font-medium",
      )}
    >
      {children}
    </Link>
  )
}

/** Mono second line under a table name cell (host, scenario id). */
export function SubLine({ children }: { children: ReactNode }) {
  return (
    <span className="block font-mono text-portal-micro whitespace-nowrap text-[var(--color-body)] max-[760px]:whitespace-normal max-[760px]:[overflow-wrap:anywhere]">
      {children}
    </span>
  )
}

/** A suppressed value: a lock and "Hidden", never a number. */
export function HiddenCell() {
  return (
    <span className="inline-flex items-center gap-[5px] text-[var(--color-body)]">
      <LockIcon aria-hidden="true" className="size-3.5" />
      Hidden
    </span>
  )
}

/** Muted cell with an optional trailing marker (dimension "—" cells). */
export function MutedCell({ children }: { children: ReactNode }) {
  return <span className="inline-flex items-center gap-[5px] text-[var(--color-body)]">{children}</span>
}

/** Score change: "+0.4" in success colour, "−0.3" and "0.0" in label colour. */
export function ScoreChange({ value }: { value: number }) {
  const rounded = Math.round(value * 10) / 10
  if (rounded > 0) return <span className="text-[var(--color-success-fg)]">+{rounded.toFixed(1)}</span>
  if (rounded < 0) return <span className="text-[var(--color-label)]">&minus;{Math.abs(rounded).toFixed(1)}</span>
  return <span className="text-[var(--color-label)]">0.0</span>
}
