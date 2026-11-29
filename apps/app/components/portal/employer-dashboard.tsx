"use client"

import {
  DashboardBandSection,
  DashboardBreakdown,
  DashboardStatusList,
  type DashboardBreakdownProps,
} from "@/components/portal/dashboard-breakdown"
import { DashboardHeader, type DashboardHeaderProps } from "@/components/portal/dashboard-header"
import { CompletedHero, DailyChart, type CompletedHeroProps } from "@/components/portal/dashboard-overview"
import type { DashboardBands, DashboardDay, DashboardStatus } from "@/components/portal/dashboard-types"
import { PortalPage } from "@/components/portal/portal-page"
import { StatStrip, type StatStripProps } from "@/components/portal/stat-strip"

export interface EmployerDashboardProps {
  header: DashboardHeaderProps
  hero: CompletedHeroProps
  days: DashboardDay[]
  stats: StatStripProps
  breakdown: DashboardBreakdownProps
  bands: DashboardBands
  status: DashboardStatus
}

/** Employer dashboard page body (header, hero + daily chart, stat strip, breakdown + bands + status). */
export function EmployerDashboard({ header, hero, days, stats, breakdown, bands, status }: EmployerDashboardProps) {
  return (
    <PortalPage>
      <DashboardHeader {...header} />
      <div className="grid grid-cols-[minmax(0,1fr)_minmax(0,1.85fr)] items-start gap-14 max-[1100px]:grid-cols-[minmax(0,1fr)] max-[1100px]:gap-10">
        <CompletedHero {...hero} />
        <DailyChart days={days} />
      </div>
      <StatStrip {...stats} />
      <div className="grid grid-cols-[minmax(0,2.4fr)_minmax(0,1fr)] items-start gap-14 max-[1100px]:grid-cols-[minmax(0,1fr)] max-[1100px]:gap-10">
        <div className="flex min-w-0 flex-col gap-12">
          <DashboardBreakdown {...breakdown} />
          {bands ? <DashboardBandSection bands={bands} minGroupSize={stats.minGroupSize} /> : null}
        </div>
        <DashboardStatusList status={status} />
      </div>
    </PortalPage>
  )
}
