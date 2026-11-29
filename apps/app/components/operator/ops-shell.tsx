"use client"

import { type ReactNode } from "react"
import { BuildingIcon, ChartColumnIcon, LibraryIcon } from "lucide-react"

import {
  PortalAppFrame,
  SidebarBrand,
  SidebarNav,
  SignOutButton,
  TopBarUser,
} from "@/components/portal/portal-shell"

export type OpsShellSection = "organizations" | "scenarios" | "usage"

export interface OpsShellProps {
  section: OpsShellSection
  organizationsHref: string
  /** Without it, the shell shows no Scenarios nav item. */
  scenariosHref?: string
  usageHref: string
  operatorEmail: string
  onSignOut: () => void
  children: ReactNode
}

/** Operations portal shell: Organizations / Scenarios / Usage. */
export function OpsShell({
  section,
  organizationsHref,
  scenariosHref,
  usageHref,
  operatorEmail,
  onSignOut,
  children,
}: OpsShellProps) {
  return (
    <PortalAppFrame
      sidebar={
        <>
          <SidebarBrand name="AI-Ready Workforce" subtitle="Operations" />
          <SidebarNav
            label="Operator navigation"
            items={[
              { href: organizationsHref, label: "Organizations", icon: BuildingIcon, current: section === "organizations" },
              ...(scenariosHref
                ? [{ href: scenariosHref, label: "Scenarios", icon: LibraryIcon, current: section === "scenarios" }]
                : []),
              { href: usageHref, label: "Usage", icon: ChartColumnIcon, current: section === "usage" },
            ]}
          />
        </>
      }
      topBar={
        <>
          <TopBarUser email={operatorEmail} />
          <SignOutButton onSignOut={onSignOut} />
        </>
      }
    >
      {children}
    </PortalAppFrame>
  )
}
