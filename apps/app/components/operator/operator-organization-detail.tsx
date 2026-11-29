"use client"

import Link from "next/link"
import { skipToken, useQuery } from "@tanstack/react-query"
import { useState } from "react"

import { OperatorRecentSessions } from "@/components/operator/operator-recent-sessions"
import { PendingButton } from "@/components/portal/portal-form"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { buttonVariants } from "@/components/ui/button-variants"
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card"
import { Spinner } from "@/components/ui/spinner"
import { StatusBadge } from "@/components/ui/status-badge"
import {
  Table,
  TableBody,
  TableCaption,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import {
  downloadOperatorResearchExport,
  fetchOperatorOrganization,
  fetchOperatorOrganizationActivity,
  fetchOperatorAssessmentRuns,
  fetchOperatorResearchExportJob,
  OperatorApiError,
  OPERATOR_QUERY_KEY,
  startOperatorResearchExport,
} from "@/lib/aiw/operator-client"
import {
  describeOperatorQueueHealth,
  describeOperatorTenantStatus,
  describeAssessmentRunStatus,
} from "@/lib/aiw/status-display"
import type {
  OperatorOrganizationActivityRead,
  OperatorAssessmentRun,
  OperatorTenantIsolationTier,
  OperatorTenantRead,
  ResearchExportJob,
  ResearchExportKind,
} from "@/lib/aiw/types"

const TIER_LABEL: Record<
  OperatorTenantIsolationTier,
  { label: string; variant: "neutral" | "accent" | "navy" }
> = {
  shared: { label: "Shared", variant: "neutral" },
  isolated_data: { label: "Isolated", variant: "accent" },
  dedicated: { label: "Dedicated", variant: "navy" },
}

const UTC_TIMESTAMP_FORMATTER = new Intl.DateTimeFormat("en-US", {
  month: "short",
  day: "numeric",
  year: "numeric",
  hour: "numeric",
  minute: "2-digit",
  timeZone: "UTC",
  timeZoneName: "short",
})

function errorDetail(error: unknown): string {
  if (error instanceof OperatorApiError) {
    return error.errorDetail
  }
  return "Could not reach the operator API. Check your connection and try again."
}

function isUnauthorized(error: unknown): boolean {
  return error instanceof OperatorApiError && error.status === 401
}

function isMissingOrganization(error: unknown): boolean {
  return (
    error instanceof OperatorApiError &&
    error.status === 404 &&
    error.errorCode === "operator_organization_not_found"
  )
}

function formatCount(value: number): string {
  return value.toLocaleString("en-US")
}

function formatTimestamp(value: string | null): string {
  if (value === null) {
    return "—"
  }
  return UTC_TIMESTAMP_FORMATTER.format(new Date(value))
}

function FailureDetail({ code, detail }: { code: string | null; detail: string }) {
  return (
    <>
      {code === null ? null : (
        <span className="font-mono text-[12px] text-[var(--ops-text-muted)]">{code}</span>
      )}
      <span className="text-[var(--ops-text)]">{detail}</span>
    </>
  )
}

function FailureCard({ code, detail }: { code: string; detail: string }) {
  return (
    <Card size="sm" className="rounded-[12px] border-[var(--ops-danger-border)]">
      <CardContent className="flex flex-wrap items-baseline gap-2 text-[15px]">
        <FailureDetail code={code} detail={detail} />
      </CardContent>
    </Card>
  )
}

function QueryFailure({
  title,
  error,
  onRetry,
}: {
  title: string
  error: unknown
  onRetry: () => void
}) {
  return (
    <Card
      role="alert"
      size="sm"
      className="rounded-[12px] border-[var(--ops-danger-border)] bg-[var(--ops-danger-soft)]"
    >
      <CardContent className="flex flex-col gap-3 text-[15px]">
        <div className="flex flex-col gap-1">
          <p className="font-medium text-[var(--ops-text)]">{title}</p>
          <p className="text-[var(--ops-text-muted)]">{errorDetail(error)}</p>
        </div>
        <Button variant="neutral" className="h-8 w-fit px-3 text-[14px]" onClick={onRetry}>
          Retry
        </Button>
      </CardContent>
    </Card>
  )
}

function StatCard({ label, value }: { label: string; value: number }) {
  return (
    <Card size="sm" className="rounded-[12px]">
      <CardHeader>
        <CardTitle className="text-[12px] font-medium uppercase tracking-[0.1em] text-[var(--ops-text-subtle)]">
          {label}
        </CardTitle>
      </CardHeader>
      <CardContent>
        <p className="text-[29px] font-light tabular-nums text-[var(--ops-text)]">
          {formatCount(value)}
        </p>
      </CardContent>
    </Card>
  )
}

function HealthAndUsage({ organization }: { organization: OperatorTenantRead }) {
  if (
    organization.status !== "available" ||
    organization.health === null ||
    organization.usage === null
  ) {
    return organization.error ? (
      <FailureCard code={organization.error.code} detail={organization.error.detail} />
    ) : (
      <FailureCard code="operator_response_mismatch" detail="Operator data is incomplete." />
    )
  }

  return (
    <div className="grid gap-4 xl:grid-cols-[minmax(220px,0.8fr)_minmax(0,2.2fr)]">
      <section className="flex flex-col gap-3" aria-labelledby="operator-health-heading">
        <h2 id="operator-health-heading" className="text-[16px] font-medium text-[var(--ops-text)]">
          Queue health
        </h2>
        <Card size="sm" className="h-full rounded-[12px]">
          <CardContent className="flex items-center justify-between gap-3">
            <StatusBadge display={describeOperatorQueueHealth(organization.health.status)} />
            <span className="text-[15px] tabular-nums text-[var(--ops-text-muted)]">
              {formatCount(organization.health.latency_ms)} ms
            </span>
          </CardContent>
        </Card>
      </section>
      <section className="flex flex-col gap-3" aria-labelledby="operator-usage-heading">
        <h2 id="operator-usage-heading" className="text-[16px] font-medium text-[var(--ops-text)]">
          30-day usage
        </h2>
        <div className="grid gap-3 sm:grid-cols-3">
          <StatCard label="Sessions" value={organization.usage.sessions} />
          <StatCard label="Emails sent" value={organization.usage.emails_sent} />
          <StatCard label="Reports" value={organization.usage.reports_available} />
        </div>
      </section>
    </div>
  )
}

function RecentActivity({ read }: { read: OperatorOrganizationActivityRead }) {
  if (read.status !== "available" || read.activity === null) {
    return read.error ? (
      <FailureCard code={read.error.code} detail={read.error.detail} />
    ) : (
      <FailureCard code="operator_response_mismatch" detail="Operator data is incomplete." />
    )
  }

  return (
    <div className="flex flex-col gap-4">
      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        <StatCard label="Active cases" value={read.activity.active_cases} />
        <StatCard label="Awaiting review" value={read.activity.awaiting_review} />
        <StatCard label="In-flight jobs" value={read.activity.in_flight_jobs} />
        <StatCard label="Scored sessions" value={read.activity.scored_session_count} />
      </div>
      <OperatorRecentSessions sessions={read.activity.recent_sessions} formatTimestamp={formatTimestamp} />
    </div>
  )
}

const EXPORT_POLL_INTERVAL_MS = 3_000
const RUNNING_EXPORT_STATUSES: ReadonlySet<string> = new Set(["pending", "running", "retrying"])

type ExportFailure = { code: string | null; detail: string }

type ExportScope = {
  token: string
  organizationId: string
  runId: string
  onSessionExpired: () => void
}

function exportFailure(error: unknown): ExportFailure {
  return error instanceof OperatorApiError
    ? { code: error.errorCode, detail: error.errorDetail }
    : { code: null, detail: errorDetail(error) }
}

// Saves the zip through a temporary object URL. ops-portal.tsx and
// ops-scenarios.tsx inline the same anchor steps for their own downloads.
async function saveResearchExport(scope: ExportScope, job: ResearchExportJob, signal: AbortSignal) {
  const file = await downloadOperatorResearchExport(
    scope.token,
    scope.organizationId,
    scope.runId,
    job.job_id,
    signal,
  )
  const objectUrl = URL.createObjectURL(file.blob)
  const anchor = document.createElement("a")
  anchor.href = objectUrl
  anchor.download = file.filename ?? job.filename ?? ""
  anchor.click()
  URL.revokeObjectURL(objectUrl)
}

// The poll that reads "completed" also downloads the zip, so no Effect watches the status.
async function pollResearchExport(scope: ExportScope, jobId: string, signal: AbortSignal) {
  try {
    const read = await fetchOperatorResearchExportJob(scope.token, scope.organizationId, scope.runId, jobId, signal)
    const settledStatus = read.status === "completed" || read.status === "failed_permanent"
    if (!settledStatus && !RUNNING_EXPORT_STATUSES.has(read.status)) {
      throw new OperatorApiError("Operator data is incomplete.", 200, "operator_response_mismatch")
    }
    if (read.status === "completed") await saveResearchExport(scope, read, signal)
    return read
  } catch (error) {
    if (isUnauthorized(error)) scope.onSessionExpired()
    throw error
  }
}

// One raw or derived export: a click starts a worker job, the status query polls
// it, and the poll that reads "completed" downloads the zip. Each kind owns its
// own state, so one running job never blocks the other control.
function useResearchExport(scope: ExportScope, kind: ResearchExportKind) {
  const [start, setStart] = useState<{ pending: boolean; jobId: string | null; error: unknown }>({
    pending: false,
    jobId: null,
    error: null,
  })
  const jobId = start.jobId
  const job = useQuery({
    queryKey: [...OPERATOR_QUERY_KEY, "researchExportJob", scope.organizationId, scope.runId, jobId],
    queryFn: jobId === null ? skipToken : ({ signal }) => pollResearchExport(scope, jobId, signal),
    // No refetch on focus, reconnect, or remount: a refetch of a completed job
    // would download the zip again. Only the poll below fetches after the first read.
    // staleTime alone is not enough: a failed first read leaves no data, and a
    // query with no data is stale, so the four flags also cover that case.
    staleTime: Infinity,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
    refetchOnMount: false,
    retryOnMount: false,
    refetchInterval: (query) =>
      query.state.status === "success" && RUNNING_EXPORT_STATUSES.has(query.state.data?.status ?? "")
        ? EXPORT_POLL_INTERVAL_MS
        : false,
    // An export runs for minutes; the download still starts while the tab is in the background.
    refetchIntervalInBackground: true,
    retry: false,
  })

  const settled = job.isError || (job.data !== undefined && !RUNNING_EXPORT_STATUSES.has(job.data.status))
  const running = start.pending || (jobId !== null && !settled)
  const failure: ExportFailure | null =
    start.error !== null
      ? exportFailure(start.error)
      : job.isError
        ? exportFailure(job.error)
        : job.data?.status === "failed_permanent"
          ? { code: job.data.error_code, detail: "Export failed. Try again." }
          : null

  async function run() {
    if (running) return
    setStart({ pending: true, jobId: null, error: null })
    try {
      const started = await startOperatorResearchExport(scope.token, scope.organizationId, scope.runId, kind)
      setStart({ pending: false, jobId: started.job_id, error: null })
    } catch (error) {
      if (isUnauthorized(error)) scope.onSessionExpired()
      setStart({ pending: false, jobId: null, error })
    }
  }

  return { running, failure, run }
}

function RunExports(scope: ExportScope) {
  const raw = useResearchExport(scope, "raw")
  const derived = useResearchExport(scope, "derived")
  const controls = [
    { kind: "raw", label: "Raw export", ...raw },
    { kind: "derived", label: "Derived export", ...derived },
  ]
  return (
    <div className="flex flex-col gap-2">
      <div className="flex flex-wrap items-center gap-2">
        {controls.map((control) => (
          <PendingButton
            key={control.kind}
            type="button"
            variant="neutral"
            size="sm"
            pending={control.running}
            onClick={() => void control.run()}
          >
            {control.label}
          </PendingButton>
        ))}
      </div>
      {controls.map((control) =>
        control.failure ? (
          <p key={control.kind} role="alert" className="flex flex-wrap items-baseline gap-2 text-[15px]">
            <span className="font-medium text-[var(--ops-text)]">{control.label}</span>
            <FailureDetail code={control.failure.code} detail={control.failure.detail} />
          </p>
        ) : null,
      )}
    </div>
  )
}

function AssessmentRuns({
  runs,
  token,
  organizationId,
  onSessionExpired,
}: {
  runs: OperatorAssessmentRun[]
  token: string
  organizationId: string
  onSessionExpired: () => void
}) {
  return (
    <Card size="sm" className="rounded-[12px] py-0">
      <Table>
        <TableCaption className="sr-only">Assessment runs and research exports.</TableCaption>
        <TableHeader>
          <TableRow>
            <TableHead scope="col">Run</TableHead>
            <TableHead scope="col">Status</TableHead>
            <TableHead scope="col">Created</TableHead>
            <TableHead scope="col">Exports</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {runs.length === 0 ? (
            <TableRow>
              <TableCell colSpan={4} className="py-8 text-center text-[var(--ops-text-subtle)]">
                No assessment runs.
              </TableCell>
            </TableRow>
          ) : (
            runs.map((run) => (
              <TableRow key={run.id}>
                  <TableHead scope="row" className="font-normal">
                    <span className="block text-[var(--ops-text)]">{run.title}</span>
                    <span className="block font-mono text-[12px] text-[var(--ops-text-subtle)]">
                      {run.id.slice(0, 8)}
                    </span>
                  </TableHead>
                  <TableCell>
                    <StatusBadge display={describeAssessmentRunStatus(run.status)} />
                  </TableCell>
                  <TableCell className="tabular-nums text-[var(--ops-text-muted)]">
                    {formatTimestamp(run.created_at)}
                  </TableCell>
                  <TableCell>
                    <RunExports
                      token={token}
                      organizationId={organizationId}
                      runId={run.id}
                      onSessionExpired={onSessionExpired}
                    />
                  </TableCell>
              </TableRow>
            ))
          )}
        </TableBody>
      </Table>
    </Card>
  )
}

export function OperatorOrganizationDetail({
  token,
  expiresAt,
  organizationId,
  onSessionExpired,
}: {
  token: string
  expiresAt: string
  organizationId: string
  onSessionExpired: () => void
}) {
  async function loadOrganization(signal?: AbortSignal) {
    try {
      return await fetchOperatorOrganization(token, organizationId, signal)
    } catch (error) {
      if (isUnauthorized(error)) {
        onSessionExpired()
      }
      throw error
    }
  }

  async function loadActivity(signal?: AbortSignal) {
    try {
      return await fetchOperatorOrganizationActivity(token, organizationId, signal)
    } catch (error) {
      if (isUnauthorized(error)) {
        onSessionExpired()
      }
      throw error
    }
  }

  async function loadAssessmentRuns(signal?: AbortSignal) {
    try {
      return await fetchOperatorAssessmentRuns(token, organizationId, signal)
    } catch (error) {
      if (isUnauthorized(error)) {
        onSessionExpired()
      }
      throw error
    }
  }

  const organizationQuery = useQuery({
    queryKey: [...OPERATOR_QUERY_KEY, "organization", expiresAt, organizationId],
    queryFn: ({ signal }) => loadOrganization(signal),
    retry: false,
  })
  const organization = organizationQuery.data
  const activityQuery = useQuery({
    queryKey: [...OPERATOR_QUERY_KEY, "organizationActivity", expiresAt, organizationId],
    queryFn: ({ signal }) => loadActivity(signal),
    enabled: organization?.status === "available",
    retry: false,
  })
  const assessmentRunsQuery = useQuery({
    queryKey: [...OPERATOR_QUERY_KEY, "assessmentRuns", expiresAt, organizationId],
    queryFn: ({ signal }) => loadAssessmentRuns(signal),
    retry: false,
  })

  if (organizationQuery.isPending) {
    return (
      <div
        role="status"
        aria-label="Loading organization…"
        className="flex items-center justify-center gap-2 rounded-[12px] border border-[var(--ops-border)] bg-[var(--ops-surface)] px-4 py-12 text-[15px] text-[var(--ops-text-subtle)]"
      >
        <Spinner aria-hidden="true" className="size-4" />
        Loading organization…
      </div>
    )
  }

  if (organizationQuery.isError) {
    if (isMissingOrganization(organizationQuery.error)) {
      return (
        <Card role="alert" size="sm" className="rounded-[12px]">
          <CardContent className="flex flex-col items-start gap-3 text-[15px]">
            <p className="font-medium text-[var(--ops-text)]">Organization not found.</p>
            <Link href="/operator" className={buttonVariants({ variant: "neutral", size: "sm" })}>
              Back to organizations
            </Link>
          </CardContent>
        </Card>
      )
    }
    return (
      <QueryFailure
        title="Could not load organization."
        error={organizationQuery.error}
        onRetry={() => organizationQuery.refetch()}
      />
    )
  }

  if (!organization) {
    return <FailureCard code="operator_response_mismatch" detail="Operator data is incomplete." />
  }

  const tier = organization.isolation_tier ? TIER_LABEL[organization.isolation_tier] : null
  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-col items-start gap-3">
        <Link href="/operator" className={buttonVariants({ variant: "ghost", size: "sm" })}>
          Back to organizations
        </Link>
        <div className="flex flex-wrap items-center gap-3">
          <h1 className="text-[25px] font-light tracking-[-0.02em] text-[var(--ops-text)]">
            {organization.name}
          </h1>
          <StatusBadge display={describeOperatorTenantStatus(organization.status)} />
          {tier ? <Badge variant={tier.variant}>{tier.label}</Badge> : null}
        </div>
        <span className="font-mono text-[12px] text-[var(--ops-text-subtle)]">
          {organization.slug} · {organization.kind}
        </span>
      </div>

      <HealthAndUsage organization={organization} />

      <section className="flex flex-col gap-3" aria-labelledby="operator-assessment-runs-heading">
        <h2
          id="operator-assessment-runs-heading"
          className="text-[16px] font-medium text-[var(--ops-text)]"
        >
          Assessment runs
        </h2>
        {assessmentRunsQuery.isPending ? (
          <div
            role="status"
            aria-label="Loading assessment runs…"
            className="flex items-center justify-center gap-2 rounded-[12px] border border-[var(--ops-border)] bg-[var(--ops-surface)] px-4 py-10 text-[15px] text-[var(--ops-text-subtle)]"
          >
            <Spinner aria-hidden="true" className="size-4" />
            Loading assessment runs…
          </div>
        ) : assessmentRunsQuery.isError ? (
          <QueryFailure
            title="Could not load assessment runs."
            error={assessmentRunsQuery.error}
            onRetry={() => assessmentRunsQuery.refetch()}
          />
        ) : assessmentRunsQuery.data ? (
          <AssessmentRuns
            runs={assessmentRunsQuery.data.items}
            token={token}
            organizationId={organizationId}
            onSessionExpired={onSessionExpired}
          />
        ) : (
          <FailureCard code="operator_response_mismatch" detail="Operator data is incomplete." />
        )}
      </section>

      {organization.status === "available" ? (
        <section className="flex flex-col gap-3" aria-labelledby="operator-activity-heading">
          <h2 id="operator-activity-heading" className="text-[16px] font-medium text-[var(--ops-text)]">
            Recent sessions
          </h2>
          {activityQuery.isPending ? (
            <div
              role="status"
              aria-label="Loading recent sessions…"
              className="flex items-center justify-center gap-2 rounded-[12px] border border-[var(--ops-border)] bg-[var(--ops-surface)] px-4 py-10 text-[15px] text-[var(--ops-text-subtle)]"
            >
              <Spinner aria-hidden="true" className="size-4" />
              Loading recent sessions…
            </div>
          ) : activityQuery.isError ? (
            <QueryFailure
              title="Could not load recent sessions."
              error={activityQuery.error}
              onRetry={() => activityQuery.refetch()}
            />
          ) : activityQuery.data ? (
            <RecentActivity read={activityQuery.data} />
          ) : (
            <FailureCard code="operator_response_mismatch" detail="Operator data is incomplete." />
          )}
        </section>
      ) : null}
    </div>
  )
}
