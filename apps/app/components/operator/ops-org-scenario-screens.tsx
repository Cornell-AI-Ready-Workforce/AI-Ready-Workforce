"use client"

import { startTransition, useState } from "react"
import { useRouter } from "next/navigation"

import { OperatorLoading, OperatorReadError, useOperatorQuery } from "@/components/operator/operator-query"
import type { ActiveOperatorSession } from "@/components/operator/operator-session-gate"
import {
  EditOrganizationDialog,
  type EditOrganizationChanges,
  type OrganizationFields,
} from "@/components/operator/edit-organization-dialog"
import { OrgDetailHeader, OrgStaffSection } from "@/components/operator/ops-organization-detail"
import { detailHref, orgHost, ORGANIZATIONS_HREF } from "@/components/operator/ops-portal-links"
import { OpsPortalShell, PageAlert } from "@/components/operator/ops-portal-shell"
import { OrgScenarioSections, ScenarioDetailBody, ScenarioLibraryBody } from "@/components/operator/ops-scenarios"
import { EmployeeReset } from "@/components/portal/employee-reset"
import { formatDate } from "@/components/portal/portal-format"
import { PortalPage } from "@/components/portal/portal-page"
import { staffAddErrorMessage, staffDisableErrorMessage, useStaffManagement } from "@/hooks/use-staff-management"
import {
  addOperatorOrganizationStaff,
  createOperatorStaffSetupLink,
  disableOperatorStaff,
  enterOperatorPortalView,
  fetchOperatorAssessmentRuns,
  fetchOperatorOrganization,
  fetchOperatorOrganizationEntry,
  fetchOperatorOrganizationStaff,
  OperatorApiError,
  operatorErrorMessage,
  replaceOperatorOrganizationEntry,
  resetOperatorEmployee,
  updateOperatorOrganization,
} from "@/lib/aiw/operator-client"
import type { OrgStaffMember } from "@/lib/aiw/types"

// Operations portal (WS23): the org detail (scenarios, staff, employees) and
// the scenario library. Both read ops-scenarios.tsx, so they share a module,
// which ops-portal.tsx loads once the operator is signed in.

function StaffSection({
  session,
  organizationId,
  members,
  emailDomain,
  refresh,
}: {
  session: ActiveOperatorSession
  organizationId: string
  members: OrgStaffMember[]
  emailDomain: string | null
  refresh: () => void
}) {
  // A 401 on a write ends the session like a 401 on a read.
  function guard<T>(request: Promise<T>): Promise<T> {
    return request.catch((error: unknown) => {
      if (error instanceof OperatorApiError && error.status === 401) session.onSessionExpired()
      throw error
    })
  }
  const staff = useStaffManagement(members, emailDomain, {
    add: (input) => guard(addOperatorOrganizationStaff(session.token, organizationId, input)),
    newSetupLink: (id) => guard(createOperatorStaffSetupLink(session.token, organizationId, id)),
    disable: (id) => guard(disableOperatorStaff(session.token, organizationId, id)),
    refresh,
    addErrorMessage: (error) => (error instanceof OperatorApiError ? staffAddErrorMessage(error.errorCode, emailDomain) : null),
    disableErrorMessage: (error) => (error instanceof OperatorApiError ? staffDisableErrorMessage(error.errorCode) : null),
    errorMessage: operatorErrorMessage,
  })
  return (
    <>
      {staff.actionError ? <PageAlert>{staff.actionError}</PageAlert> : null}
      <OrgStaffSection {...staff.table} onOpenAdd={staff.openAdd} />
    </>
  )
}

function OrganizationEditor({
  session,
  organizationId,
  initial,
  open,
  onOpenChange,
  onSaved,
}: {
  session: ActiveOperatorSession
  organizationId: string
  initial: OrganizationFields
  open: boolean
  onOpenChange: (open: boolean) => void
  /** Re-reads the organization after a save attempt. */
  onSaved: () => Promise<unknown>
}) {
  const [save, setSave] = useState<{ pending: boolean; error: string | null }>({ pending: false, error: null })
  // Entry settings and runs load when the dialog opens.
  const entry = useOperatorQuery(
    session,
    ["organization", organizationId, "entry"],
    (signal) => fetchOperatorOrganizationEntry(session.token, organizationId, signal),
    { enabled: open },
  )
  const runs = useOperatorQuery(
    session,
    ["organization", organizationId, "runs"],
    (signal) => fetchOperatorAssessmentRuns(session.token, organizationId, signal),
    { enabled: open },
  )

  // Every close, a saved edit's included, clears the save state.
  function changeOpen(next: boolean) {
    if (!next) setSave({ pending: false, error: null })
    onOpenChange(next)
  }

  async function onSubmit(changes: EditOrganizationChanges) {
    setSave({ pending: true, error: null })
    try {
      // Two requests: when the entry replace fails after the edit lands, the
      // re-read organization becomes the dialog's baseline and Save retries the entry alone.
      if (changes.organization) await updateOperatorOrganization(session.token, organizationId, changes.organization)
      if (changes.entry) await replaceOperatorOrganizationEntry(session.token, organizationId, changes.entry)
      await Promise.all([onSaved(), changes.entry ? entry.refetch() : null])
      changeOpen(false)
    } catch (error) {
      if (error instanceof OperatorApiError && error.status === 401) session.onSessionExpired()
      setSave({ pending: false, error: operatorErrorMessage(error) })
      void onSaved()
    }
  }

  return (
    <EditOrganizationDialog
      open={open}
      onOpenChange={changeOpen}
      initial={initial}
      entry={
        entry.isError || runs.isError
          ? { state: "error", message: operatorErrorMessage(entry.error ?? runs.error) }
          : entry.data && runs.data
            ? { state: "ready", value: entry.data, runs: runs.data.items }
            : { state: "loading" }
      }
      pending={save.pending}
      error={save.error ?? undefined}
      onSubmit={(changes) => void onSubmit(changes)}
    />
  )
}

function OrganizationBody({
  session,
  organizationId,
  orgHostBase,
}: {
  session: ActiveOperatorSession
  organizationId: string
  orgHostBase: string
}) {
  const router = useRouter()
  const [enter, setEnter] = useState<{ pending: boolean; error: string | null }>({ pending: false, error: null })
  const [editOpen, setEditOpen] = useState(false)
  const organization = useOperatorQuery(session, ["organization", organizationId], (signal) =>
    fetchOperatorOrganization(session.token, organizationId, signal),
  )
  const staff = useOperatorQuery(session, ["organization", organizationId, "staff"], (signal) =>
    fetchOperatorOrganizationStaff(session.token, organizationId, signal),
  )

  async function onEnter() {
    setEnter({ pending: true, error: null })
    try {
      await enterOperatorPortalView(session.token, organizationId)
      // Activity keeps this page mounted, so reset it in the same transition as the navigation.
      startTransition(() => {
        setEnter({ pending: false, error: null })
        router.push(`${detailHref(organizationId)}/view/dashboard`)
      })
    } catch (error) {
      if (error instanceof OperatorApiError && error.status === 401) session.onSessionExpired()
      setEnter({ pending: false, error: operatorErrorMessage(error) })
    }
  }

  if (organization.isPending) return <OperatorLoading label="Loading organization" />
  if (organization.isError) {
    return (
      <OperatorReadError
        title="Couldn't load the organization"
        error={organization.error}
        onRetry={() => void organization.refetch()}
      />
    )
  }

  const org = organization.data
  return (
    <PortalPage>
      <OrgDetailHeader
        name={org.name}
        organizationsHref={ORGANIZATIONS_HREF}
        host={orgHost(org.slug, orgHostBase)}
        emailDomain={org.allowed_email_domain ?? null}
        created={org.created_at ? formatDate(org.created_at) : "—"}
        status={org.organization_status ?? null}
        researchHref={`${detailHref(organizationId)}/research`}
        onEdit={org.organization_status ? () => setEditOpen(true) : undefined}
        entering={enter.pending}
        onEnter={onEnter}
      />
      {enter.error ? <PageAlert>{enter.error}</PageAlert> : null}
      {org.organization_status ? (
        <OrganizationEditor
          session={session}
          organizationId={organizationId}
          initial={{ name: org.name, emailDomain: org.allowed_email_domain ?? null, status: org.organization_status }}
          open={editOpen}
          onOpenChange={setEditOpen}
          onSaved={() => organization.refetch()}
        />
      ) : null}
      <OrgScenarioSections
        session={session}
        organizationId={organizationId}
        emailDomain={org.allowed_email_domain ?? null}
        staff={
          staff.isPending ? (
            <OperatorLoading label="Loading staff" />
          ) : staff.isError ? (
            <PageAlert>{operatorErrorMessage(staff.error)}</PageAlert>
          ) : (
            <StaffSection
              session={session}
              organizationId={organizationId}
              members={staff.data.items}
              emailDomain={org.allowed_email_domain ?? null}
              refresh={() => void staff.refetch()}
            />
          )
        }
        employeeReset={
          <EmployeeReset
            onReset={(input) => resetOperatorEmployee(session.token, organizationId, input)}
            describeFailure={(error) => {
              const response = error instanceof OperatorApiError ? error : null
              if (response?.status === 401) session.onSessionExpired()
              return { status: response?.status ?? 0, code: response?.errorCode ?? "", message: operatorErrorMessage(error) }
            }}
          />
        }
      />
    </PortalPage>
  )
}

export function ScenariosContent({ session }: { session: ActiveOperatorSession }) {
  return (
    <OpsPortalShell session={session} section="scenarios">
      <ScenarioLibraryBody session={session} />
    </OpsPortalShell>
  )
}

export function ScenarioContent({
  session,
  scenarioId,
  orgHostBase,
}: {
  session: ActiveOperatorSession
  scenarioId: string
  orgHostBase: string
}) {
  return (
    <OpsPortalShell session={session} section="scenarios">
      <ScenarioDetailBody session={session} scenarioId={scenarioId} orgHostBase={orgHostBase} />
    </OpsPortalShell>
  )
}

export function OrganizationContent({
  session,
  organizationId,
  orgHostBase,
}: {
  session: ActiveOperatorSession
  organizationId: string
  orgHostBase: string
}) {
  return (
    <OpsPortalShell session={session} section="organizations">
      <OrganizationBody session={session} organizationId={organizationId} orgHostBase={orgHostBase} />
    </OpsPortalShell>
  )
}
