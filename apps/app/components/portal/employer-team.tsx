"use client"

import { type ReactNode } from "react"
import { PlusIcon } from "lucide-react"

import { DecisionMarker } from "@/components/portal/decision-marker"
import { PageHead, PageHeadGroup, PageTitle, PortalPage } from "@/components/portal/portal-page"
import { StaffTable, type StaffTableProps } from "@/components/portal/staff-table"
import { Button } from "@/components/ui/button"

export type EmployerTeamProps = Omit<StaffTableProps, "showRoleDecision" | "sharedColumns"> & {
  onOpenAdd: () => void
  /** The section below the staff table. */
  children?: ReactNode
}

/** Employer "Team" page body; read only in the operator view. */
export function EmployerTeam({ onOpenAdd, children, ...table }: EmployerTeamProps) {
  const readOnly = table.readOnly ?? false
  return (
    <PortalPage>
      <PageHead>
        <PageHeadGroup>
          <PageTitle>Team</PageTitle>
        </PageHeadGroup>
        <PageHeadGroup>
          {table.addForm && !readOnly ? null : (
            <Button
              variant="primary"
              size="portal"
              disabled={readOnly}
              title={readOnly ? "Read only" : undefined}
              onClick={onOpenAdd}
            >
              <PlusIcon aria-hidden="true" />
              Add teammate
            </Button>
          )}
          <DecisionMarker tip="Open: whether org admins may add teammates themselves, or only ops admins can." />
        </PageHeadGroup>
      </PageHead>
      <StaffTable {...table} />
      {children}
    </PortalPage>
  )
}
