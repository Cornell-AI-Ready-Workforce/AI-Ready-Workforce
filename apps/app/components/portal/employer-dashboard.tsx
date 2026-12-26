"use client"

import {
  DashboardBreakdown,
  DashboardStatusList,
  type DashboardBreakdownProps,
} from "@/components/portal/dashboard-breakdown"
import { DashboardHeader, type DashboardHeaderProps } from "@/components/portal/dashboard-header"
import { CompletedHero, DailyChart, type CompletedHeroProps } from "@/components/portal/dashboard-overview"
import type { DashboardDay, DashboardStatus } from "@/components/portal/dashboard-types"
import { PortalPage } from "@/components/portal/portal-page"
import { StatStrip, type StatStripProps } from "@/components/portal/stat-strip"

export interface EmployerDashboardProps {
  header: DashboardHeaderProps
  hero: Omit<CompletedHeroProps, "from" | "to">
  days: DashboardDay[]
  stats: StatStripProps
  breakdown: DashboardBreakdownProps
  status: DashboardStatus
}

// Both rows split on the stat strip's column lines (two of five, three of
// five), and the right column starts where the strip's cell text starts.
const LEFT_COLUMN = "min-w-0 min-[1101px]:pr-9"
const RIGHT_COLUMN = "min-w-0 min-[1101px]:pl-5"

/** Employer dashboard page body (header, hero + daily chart, stat strip, breakdown + status). */
export function EmployerDashboard({ header, hero, days, stats, breakdown, status }: EmployerDashboardProps) {
  return (
    <PortalPage>
      <DashboardHeader {...header} />
      <div className="grid grid-cols-[minmax(0,2fr)_minmax(0,3fr)] max-[1100px]:grid-cols-[minmax(0,1fr)] max-[1100px]:gap-10">
        <div className={LEFT_COLUMN}>
          <CompletedHero {...hero} from={header.from} to={header.to} />
        </div>
        <div className={RIGHT_COLUMN}>
          <DailyChart days={days} />
        </div>
      </div>
      <StatStrip {...stats} />
      <div className="grid grid-cols-[minmax(0,3fr)_minmax(0,2fr)] max-[1100px]:grid-cols-[minmax(0,1fr)] max-[1100px]:gap-10">
        <div className={LEFT_COLUMN}>
          <DashboardBreakdown {...breakdown} />
        </div>
        <div className={RIGHT_COLUMN}>
          <DashboardStatusList status={status} />
        </div>
      </div>
    </PortalPage>
  )
}
