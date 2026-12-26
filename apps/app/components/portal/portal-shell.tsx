"use client"

import Link from "next/link"
import { type ComponentType, type ReactNode } from "react"
import { EyeIcon, LayoutDashboardIcon, LogOutIcon, UsersIcon } from "lucide-react"

import { BrandMark } from "@/components/brand-mark"
import { PendingButton } from "@/components/portal/portal-form"
import { EmailText } from "@/components/portal/portal-page"
import { cn } from "@/lib/utils"

// Portal app frame (WS23 round-3 mock): 256 px sidebar spanning a 56 px top
// bar and the main area; below 760 px the sidebar stacks on top with its nav
// in a row and the user block hidden.

export interface PortalNavItem {
  href: string
  label: string
  icon: ComponentType<{ className?: string; "aria-hidden"?: boolean | "true" }>
  current: boolean
}

export function PortalAppFrame({
  banner,
  sidebar,
  topBar,
  children,
}: {
  banner?: ReactNode
  sidebar: ReactNode
  topBar: ReactNode
  children: ReactNode
}) {
  return (
    <>
      {banner}
      <div className="grid min-h-dvh grid-cols-[256px_minmax(0,1fr)] grid-rows-[auto_1fr] bg-[var(--color-canvas)] text-[var(--color-heading)] max-[760px]:grid-cols-[minmax(0,1fr)] max-[760px]:grid-rows-[auto_auto_1fr]">
        <aside className="row-span-2 flex min-w-0 flex-col border-r border-sidebar-border bg-sidebar px-3 py-2 max-[760px]:row-span-1 max-[760px]:border-r-0 max-[760px]:border-b max-[760px]:p-0">
          {sidebar}
        </aside>
        <header className="flex h-14 min-w-0 items-center justify-end gap-3 bg-[var(--color-canvas)] px-[44px] max-[760px]:h-12 max-[760px]:px-4">
          {topBar}
        </header>
        <main className="min-w-0">{children}</main>
      </div>
    </>
  )
}

export function SidebarBrand({ name, subtitle }: { name: string; subtitle?: string }) {
  return (
    <div className="flex min-w-0 items-center gap-2.5 px-2 pt-3 pb-4 max-[760px]:px-4 max-[760px]:pt-3 max-[760px]:pb-1">
      <BrandMark className="size-[34px] rounded-[var(--radius-control)] border border-[var(--color-border-default)] bg-[var(--color-surface-card)]" />
      <div className="min-w-0 leading-[1.2]">
        <b className="block truncate text-[18px] font-semibold text-sidebar-accent-foreground">{name}</b>
        {subtitle ? <span className="block text-portal-micro text-sidebar-foreground">{subtitle}</span> : null}
      </div>
    </div>
  )
}

export function SidebarNav({ label, items }: { label: string; items: PortalNavItem[] }) {
  return (
    <nav aria-label={label} className="flex flex-col gap-0.5 py-1 max-[760px]:flex-row max-[760px]:flex-wrap max-[760px]:px-2 max-[760px]:py-1.5">
      {items.map(({ href, label: itemLabel, icon: Icon, current }) => (
        <Link
          key={href}
          href={href}
          aria-current={current ? "page" : undefined}
          className={cn(
            "flex items-center gap-2.5 rounded-[var(--radius-control)] px-2.5 py-2 text-portal-body text-sidebar-foreground hover:bg-sidebar-accent hover:text-sidebar-accent-foreground",
            current && "bg-sidebar-accent font-medium text-sidebar-accent-foreground",
          )}
        >
          <Icon aria-hidden="true" className="size-4" />
          {itemLabel}
        </Link>
      ))}
    </nav>
  )
}

export function TopBarUser({ email }: { email: string }) {
  return <span className="min-w-0 truncate text-portal-small whitespace-nowrap text-[var(--color-body)]">{email}</span>
}

export function SignOutButton({ onSignOut, pending = false }: { onSignOut: () => void; pending?: boolean }) {
  return (
    <PendingButton type="button" variant="neutral" size="portal-sm" pending={pending} onClick={onSignOut}>
      Sign out
    </PendingButton>
  )
}

function initials(email: string): string {
  return email
    .split("@")[0]
    .split(".")
    .map((part) => part[0] ?? "")
    .join("")
    .slice(0, 2)
    .toUpperCase()
}

export type EmployerShellPage = "dashboard" | "team"

export type EmployerShellViewer =
  | { kind: "staff"; email: string; roleLabel: string; onSignOut: () => void; signOutPending?: boolean }
  | { kind: "operator"; operatorEmail: string; onExit: () => void; exitPending?: boolean }

export interface EmployerShellProps {
  orgName: string
  page: EmployerShellPage
  dashboardHref: string
  teamHref: string
  viewer: EmployerShellViewer
  children: ReactNode
}

/** Employer portal shell; the operator variant adds the read-only banner. */
export function EmployerShell({ orgName, page, dashboardHref, teamHref, viewer, children }: EmployerShellProps) {
  const banner =
    viewer.kind === "operator" ? (
      <div
        role="status"
        className="flex flex-wrap items-center gap-2.5 bg-[var(--color-heading)] px-[44px] py-2.5 text-[var(--color-canvas)] max-[760px]:px-4"
      >
        <span className="flex min-w-0 flex-auto flex-wrap items-center gap-2">
          <EyeIcon aria-hidden="true" className="size-4" />
          <b className="font-semibold">Operator view</b>
          <span>{orgName} · Read only</span>
        </span>
        <PendingButton
          type="button"
          variant="banner"
          size="portal-sm"
          pending={viewer.exitPending ?? false}
          onClick={viewer.onExit}
        >
          {viewer.exitPending ? null : <LogOutIcon aria-hidden="true" className="size-4" />}
          Exit
        </PendingButton>
      </div>
    ) : null

  return (
    <PortalAppFrame
      banner={banner}
      sidebar={
        <>
          <SidebarBrand name={orgName} />
          <SidebarNav
            label="Primary navigation"
            items={[
              { href: dashboardHref, label: "Dashboard", icon: LayoutDashboardIcon, current: page === "dashboard" },
              { href: teamHref, label: "Team", icon: UsersIcon, current: page === "team" },
            ]}
          />
          {viewer.kind === "staff" ? (
            <div className="mt-auto flex min-w-0 items-center gap-2.5 px-2 py-3 max-[760px]:hidden">
              <span
                aria-hidden="true"
                className="grid size-8 shrink-0 place-items-center rounded-full bg-[var(--color-heading)] text-portal-micro font-semibold text-[var(--color-canvas)]"
              >
                {initials(viewer.email)}
              </span>
              <div className="min-w-0 leading-[1.25]">
                <b className="block text-portal-small font-medium [overflow-wrap:anywhere] text-sidebar-accent-foreground">
                  <EmailText email={viewer.email} />
                </b>
                <span className="block text-portal-micro text-sidebar-foreground">{viewer.roleLabel}</span>
              </div>
            </div>
          ) : null}
        </>
      }
      topBar={
        viewer.kind === "staff" ? (
          <>
            <TopBarUser email={viewer.email} />
            <SignOutButton onSignOut={viewer.onSignOut} pending={viewer.signOutPending} />
          </>
        ) : (
          <TopBarUser email={viewer.operatorEmail} />
        )
      }
    >
      {children}
    </PortalAppFrame>
  )
}
