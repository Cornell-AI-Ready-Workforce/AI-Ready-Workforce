"use client"

import { startTransition, useState, type ReactNode } from "react"
import { useRouter } from "next/navigation"

import {
  CreateOrganizationDialog,
  type CreateOrganizationErrors,
  type CreateOrganizationInput,
} from "@/components/operator/create-organization-dialog"
import {
  OperatorLoading,
  OperatorReadError,
  useOperatorQuery,
} from "@/components/operator/operator-query"
import { OperatorSessionGate, type ActiveOperatorSession } from "@/components/operator/operator-session-gate"
import {
  EditOrganizationDialog,
  type EditOrganizationChanges,
  type OrganizationFields,
} from "@/components/operator/edit-organization-dialog"
import { OrgDetailHeader, OrgStaffSection } from "@/components/operator/ops-organization-detail"
import { OpsOrganizations, type OpsOrganizationRow } from "@/components/operator/ops-organizations"
import { OrgScenarioSections, ScenarioDetailBody, ScenarioLibraryBody, SCENARIOS_HREF } from "@/components/operator/ops-scenarios"
import { OpsShell, type OpsShellSection } from "@/components/operator/ops-shell"
import { OpsUsage } from "@/components/operator/ops-usage"
import { formatDate } from "@/components/portal/portal-format"
import { PortalPage } from "@/components/portal/portal-page"
import { Alert, AlertDescription } from "@/components/ui/alert"
import { staffAddErrorMessage, staffDisableErrorMessage, useStaffManagement } from "@/hooks/use-staff-management"
import { useOperatorSessionExpiry } from "@/hooks/use-operator-session-expiry"
import {
  addOperatorOrganizationStaff,
  createOperatorOrganization,
  createOperatorStaffSetupLink,
  disableOperatorStaff,
  downloadOperatorCandidateData,
  enterOperatorPortalView,
  fetchOperatorAssessmentRuns,
  fetchOperatorOrganization,
  fetchOperatorOrganizationEntry,
  fetchOperatorOrganizations,
  fetchOperatorOrganizationStaff,
  fetchOperatorSession,
  OperatorApiError,
  operatorErrorMessage,
  OPERATOR_ORG_MAX_LIMIT,
  replaceOperatorOrganizationEntry,
  updateOperatorOrganization,
} from "@/lib/aiw/operator-client"
import { describeOperatorTenantStatus, unknownStatus } from "@/lib/aiw/status-display"
import type { OperatorTenantRead, OrgStaffMember } from "@/lib/aiw/types"

// Operations portal (WS23) on the platform host: organizations list with the
// create dialog, the org detail (scenarios, staff, employees), the
// scenario library and usage. Operator
// JWTs live in sessionStorage, so every call runs client side through the
// operator BFF routes.

const ORGANIZATIONS_HREF = "/operator"
const USAGE_HREF = "/operator/usage"

const PAGE_SIZE = Math.min(50, OPERATOR_ORG_MAX_LIMIT)
const RESPONSE_MISMATCH = { code: "operator_response_mismatch", detail: "Operator data is incomplete." }

const detailHref = (organizationId: string) => `${ORGANIZATIONS_HREF}/organizations/${encodeURIComponent(organizationId)}`

/** `orgHostBase` comes from the server page, which alone can read AIW_APP_BASE_DOMAIN. */
const orgHost = (slug: string, orgHostBase: string) => `${slug}.${orgHostBase}`

// Mirrors the backend OrgCreateRequest validators so the mock's field
// messages show before the request.
const RESERVED_SLUGS = new Set(["app", "api", "rf", "www", "mail", "ops", "operator"])
const SLUG = /^[a-z0-9](?:[a-z0-9-]{0,30}[a-z0-9])?$/
const DOMAIN = /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$/

function validateOrganization(input: CreateOrganizationInput): CreateOrganizationErrors {
  const errors: CreateOrganizationErrors = {}
  if (!input.name) errors.name = "Enter a name."
  if (!SLUG.test(input.slug)) errors.slug = "Use lowercase letters, digits and hyphens."
  else if (RESERVED_SLUGS.has(input.slug)) errors.slug = "This slug is taken."
  if (!DOMAIN.test(input.emailDomain)) errors.emailDomain = "Enter a domain such as example.com."
  return errors
}

function PageAlert({ children }: { children: ReactNode }) {
  return (
    <Alert className="max-w-xl">
      <AlertDescription>{children}</AlertDescription>
    </Alert>
  )
}

function OpsPortalShell({
  session,
  section,
  children,
}: {
  session: ActiveOperatorSession
  section: OpsShellSection
  children: ReactNode
}) {
  useOperatorSessionExpiry(session.expiresAt, session.onSessionExpired)
  const identity = useOperatorQuery(session, ["session"], (signal) => fetchOperatorSession(session.token, signal))
  return (
    <OpsShell
      section={section}
      organizationsHref={ORGANIZATIONS_HREF}
      scenariosHref={SCENARIOS_HREF}
      usageHref={USAGE_HREF}
      operatorEmail={identity.data?.subject ?? ""}
      onSignOut={session.onSignOut}
    >
      {identity.isPending ? (
        <OperatorLoading label="Loading operator identity" />
      ) : identity.isError ? (
        <OperatorReadError title="Couldn't load operator identity" error={identity.error} onRetry={() => void identity.refetch()} />
      ) : (
        children
      )}
    </OpsShell>
  )
}

function readFailure(org: OperatorTenantRead): OpsOrganizationRow["readFailure"] {
  if (org.status === "available" && !org.error) return null
  if (org.status === "available" || !org.error) return { status: unknownStatus(RESPONSE_MISMATCH.code), ...RESPONSE_MISMATCH }
  return { status: describeOperatorTenantStatus(org.status), code: org.error.code, detail: org.error.detail }
}

function organizationRowFromDto(org: OperatorTenantRead, orgHostBase: string): OpsOrganizationRow {
  return {
    slug: org.slug,
    name: org.name,
    host: orgHost(org.slug, orgHostBase),
    emailDomain: org.allowed_email_domain ?? null,
    scenarioCount: org.assigned_scenario_count ?? null,
    staffCount: org.staff_count ?? null,
    employeesEntered: org.entered_count ?? null,
    employeesCompleted: org.completed_count ?? null,
    lastActivity: org.last_activity_at ? formatDate(org.last_activity_at) : null,
    href: detailHref(org.organization_id),
    readFailure: readFailure(org),
    activityError: org.portal_activity_error ?? null,
  }
}

function OrganizationsBody({ session, orgHostBase }: { session: ActiveOperatorSession; orgHostBase: string }) {
  const router = useRouter()
  const [dialogOpen, setDialogOpen] = useState(false)
  const [create, setCreate] = useState<{ pending: boolean; errors: CreateOrganizationErrors; error: string | null }>({
    pending: false,
    errors: {},
    error: null,
  })
  const [download, setDownload] = useState<{ pending: boolean; error: string | null }>({ pending: false, error: null })
  const [offset, setOffset] = useState(0)
  const organizations = useOperatorQuery(
    session,
    ["organizations", offset],
    (signal) => fetchOperatorOrganizations(session.token, { offset, limit: PAGE_SIZE }, signal),
    { keepPrevious: true },
  )

  async function onSubmit(input: CreateOrganizationInput) {
    const errors = validateOrganization(input)
    if (Object.keys(errors).length > 0) {
      setCreate({ pending: false, errors, error: null })
      return
    }
    setCreate({ pending: true, errors: {}, error: null })
    try {
      const created = await createOperatorOrganization(session.token, {
        name: input.name,
        slug: input.slug,
        allowed_email_domain: input.emailDomain,
      })
      // Activity keeps this page mounted, so reset it in the same transition as the navigation.
      startTransition(() => {
        setCreate({ pending: false, errors: {}, error: null })
        setDialogOpen(false)
        router.push(detailHref(created.organization_id))
      })
    } catch (error) {
      if (error instanceof OperatorApiError && error.status === 401) session.onSessionExpired()
      if (error instanceof OperatorApiError && error.status === 409) {
        setCreate({ pending: false, errors: { slug: "This slug is taken." }, error: null })
      } else {
        setCreate({ pending: false, errors: {}, error: operatorErrorMessage(error) })
      }
    }
  }

  // Moved unchanged from the pre-WS23 organizations roster.
  async function onDownloadCandidateData() {
    if (download.pending) return
    setDownload({ pending: true, error: null })
    try {
      const result = await downloadOperatorCandidateData(session.token)
      const objectUrl = URL.createObjectURL(result.blob)
      const anchor = document.createElement("a")
      anchor.href = objectUrl
      anchor.download = result.filename
      anchor.click()
      URL.revokeObjectURL(objectUrl)
      setDownload({ pending: false, error: null })
    } catch (error) {
      if (error instanceof OperatorApiError && error.status === 401) session.onSessionExpired()
      setDownload({ pending: false, error: operatorErrorMessage(error) })
    }
  }

  if (organizations.isPending) return <OperatorLoading label="Loading organizations" />
  if (organizations.isError) {
    return (
      <OperatorReadError
        title="Couldn't load organizations"
        error={organizations.error}
        onRetry={() => void organizations.refetch()}
      />
    )
  }

  const page = organizations.data
  // The list shrank under this page (items: [], offset past the end): go back
  // to the last page that has rows. State adjusted during render, not in an Effect.
  const lastOffset = Math.max(0, Math.ceil(page.total / PAGE_SIZE) - 1) * PAGE_SIZE
  if (page.items.length === 0 && page.offset > lastOffset && !organizations.isPlaceholderData && offset !== lastOffset) {
    setOffset(lastOffset)
  }
  return (
    <>
      <OpsOrganizations
        organizations={page.items.map((org) => organizationRowFromDto(org, orgHostBase))}
        onDownloadCandidateData={() => void onDownloadCandidateData()}
        downloadingCandidateData={download.pending}
        notice={download.error ? <PageAlert>{download.error}</PageAlert> : null}
        pagination={{
          start: page.items.length > 0 ? page.offset + 1 : 0,
          end: page.offset + page.items.length,
          total: page.total,
          // isFetching also covers a cached page that refetches on return.
          loading: organizations.isPlaceholderData || organizations.isFetching,
          onPrevious: page.offset > 0 ? () => setOffset(Math.max(0, page.offset - PAGE_SIZE)) : undefined,
          onNext: page.offset + page.items.length < page.total ? () => setOffset(page.offset + PAGE_SIZE) : undefined,
        }}
        onCreate={() => {
          setCreate({ pending: false, errors: {}, error: null })
          setDialogOpen(true)
        }}
      />
      <CreateOrganizationDialog
        open={dialogOpen}
        onOpenChange={setDialogOpen}
        baseHost={orgHostBase}
        errors={create.errors}
        formError={create.error ?? undefined}
        pending={create.pending}
        onSubmit={onSubmit}
      />
    </>
  )
}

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
      />
    </PortalPage>
  )
}

/** `orgHostBase` is the server-resolved host that org hosts sit under. */
export function OpsOrganizationsScreen({ orgHostBase }: { orgHostBase: string }) {
  return (
    <OperatorSessionGate>
      {(session) => (
        <OpsPortalShell key={session.expiresAt} session={session} section="organizations">
          <OrganizationsBody session={session} orgHostBase={orgHostBase} />
        </OpsPortalShell>
      )}
    </OperatorSessionGate>
  )
}

export function OpsScenariosScreen() {
  return (
    <OperatorSessionGate>
      {(session) => (
        <OpsPortalShell key={session.expiresAt} session={session} section="scenarios">
          <ScenarioLibraryBody session={session} />
        </OpsPortalShell>
      )}
    </OperatorSessionGate>
  )
}

export function OpsScenarioScreen({ scenarioId, orgHostBase }: { scenarioId: string; orgHostBase: string }) {
  return (
    <OperatorSessionGate>
      {(session) => (
        <OpsPortalShell key={session.expiresAt} session={session} section="scenarios">
          <ScenarioDetailBody session={session} scenarioId={scenarioId} orgHostBase={orgHostBase} />
        </OpsPortalShell>
      )}
    </OperatorSessionGate>
  )
}

export function OpsOrganizationScreen({ organizationId, orgHostBase }: { organizationId: string; orgHostBase: string }) {
  return (
    <OperatorSessionGate>
      {(session) => (
        <OpsPortalShell key={session.expiresAt} session={session} section="organizations">
          <OrganizationBody session={session} organizationId={organizationId} orgHostBase={orgHostBase} />
        </OpsPortalShell>
      )}
    </OperatorSessionGate>
  )
}

export function OpsUsageScreen() {
  return (
    <OperatorSessionGate>
      {(session) => (
        <OpsPortalShell key={session.expiresAt} session={session} section="usage">
          <OpsUsage session={session} />
        </OpsPortalShell>
      )}
    </OperatorSessionGate>
  )
}
