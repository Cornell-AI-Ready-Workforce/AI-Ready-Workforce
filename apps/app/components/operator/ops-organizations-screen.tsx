"use client"

import { startTransition, useState } from "react"
import { useRouter } from "next/navigation"

import {
  CreateOrganizationDialog,
  type CreateOrganizationErrors,
  type CreateOrganizationInput,
} from "@/components/operator/create-organization-dialog"
import { OperatorLoading, OperatorReadError, useOperatorQuery } from "@/components/operator/operator-query"
import { OperatorSessionGate, type ActiveOperatorSession } from "@/components/operator/operator-session-gate"
import { OpsOrganizations, type OpsOrganizationRow } from "@/components/operator/ops-organizations"
import { detailHref, orgHost } from "@/components/operator/ops-portal-links"
import { OpsPortalShell, PageAlert } from "@/components/operator/ops-portal-shell"
import { formatDate } from "@/components/portal/portal-format"
import {
  createOperatorOrganization,
  downloadOperatorCandidateData,
  fetchOperatorOrganizations,
  OperatorApiError,
  operatorErrorMessage,
  OPERATOR_ORG_MAX_LIMIT,
} from "@/lib/aiw/operator-client"
import { describeOperatorTenantStatus, unknownStatus } from "@/lib/aiw/status-display"
import type { OperatorTenantRead } from "@/lib/aiw/types"

// The operator organizations list (/operator) with the create dialog.

const PAGE_SIZE = Math.min(50, OPERATOR_ORG_MAX_LIMIT)
const RESPONSE_MISMATCH = { code: "operator_response_mismatch", detail: "Operator data is incomplete." }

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
