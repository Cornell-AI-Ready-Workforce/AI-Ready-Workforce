"use client"

import { useRef, useState, type ReactNode } from "react"
import { useQueryClient } from "@tanstack/react-query"
import { EyeIcon } from "lucide-react"

import { AddScenarioDialog, type ScenarioArm } from "@/components/operator/add-scenario-dialog"
import { previewEmployeeCsv } from "@/components/operator/employee-csv"
import { OperatorLoading, OperatorReadError, useOperatorQuery } from "@/components/operator/operator-query"
import type { ActiveOperatorSession } from "@/components/operator/operator-session-gate"
import {
  AssignedScenariosSection,
  EmployeesSection,
  type UploadBatchRow,
} from "@/components/operator/ops-organization-detail"
import { writeErrorMessage } from "@/components/operator/ops-write-errors"
import {
  ScenarioAvailabilityPanel,
  type ScenarioRegistrationInput,
} from "@/components/operator/scenario-availability-panel"
import { ScenarioDetail, ScenarioLibrary, type ScenarioSummary } from "@/components/operator/scenario-library"
import type { PickerScenario } from "@/components/operator/scenario-picker"
import { UploadCsvDialog, type UploadCsvFile } from "@/components/operator/upload-csv-dialog"
import { DialogCancelButton, PortalDialog, PortalDialogForm } from "@/components/portal/portal-dialog"
import { formatDate } from "@/components/portal/portal-format"
import { FieldError, PendingButton } from "@/components/portal/portal-form"
import { Alert, AlertDescription } from "@/components/ui/alert"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import {
  assignOperatorScenario,
  downloadOperatorEmployeeLinks,
  fetchOperatorAssignedScenarios,
  fetchOperatorEmployeeUploads,
  fetchOperatorOrganizations,
  fetchOperatorScenario,
  fetchOperatorScenarioOptions,
  fetchOperatorScenarios,
  OperatorApiError,
  operatorErrorMessage,
  OPERATOR_ORG_MAX_LIMIT,
  OPERATOR_QUERY_KEY,
  registerOperatorScenario,
  removeOperatorScenario,
  retireOperatorScenario,
  startOperatorScenarioPreview,
  uploadOperatorEmployees,
} from "@/lib/aiw/operator-client"
import { runArmSummary } from "@/lib/aiw/run-arm"
import type { ScenarioRead } from "@/lib/aiw/types"

// WS23 scenario library pages and the org detail's assigned-scenarios and
// employees sections, wired to the operator BFF routes.

export const SCENARIOS_HREF = "/operator/scenarios"

const scenarioHref = (scenarioId: string) => `${SCENARIOS_HREF}/${encodeURIComponent(scenarioId)}`
const organizationHref = (organizationId: string) => `/operator/organizations/${encodeURIComponent(organizationId)}`

// Open decisions the round-3 mock pins to specific library scenarios (by
// Scenario ID). The mock's Recovery Day v3 note described the mock's own
// status, which live data now reports, so it is not carried over.
const STATUS_DECISIONS: Record<string, string> = {
  "pro-intake": "Open: its publish file records approval; production publication is unverified.",
  "generator-smoke": "Open: whether this synthetic demo sample belongs in the library.",
}

// idempotency_key_reused: the attempt's key already belongs to other content,
// so the caller drops the attempt and the next try sends a new key.
const isReusedKey = (error: unknown) => error instanceof OperatorApiError && error.errorCode === "idempotency_key_reused"

function Notice({ children }: { children: ReactNode }) {
  return (
    <Alert className="max-w-xl">
      <AlertDescription>{children}</AlertDescription>
    </Alert>
  )
}

function availableTo(scenario: ScenarioRead): string {
  if (scenario.availability === "all") return "All organizations"
  if (scenario.availability === "restricted") return scenario.organization_name ?? "—"
  // Not registered yet: no availability.
  return "—"
}

function scenarioSummary(scenario: ScenarioRead): ScenarioSummary {
  return {
    id: scenario.id,
    scenarioId: scenario.slug ?? null,
    name: scenario.name,
    href: scenarioHref(scenario.id),
    taskMinutes: scenario.time_limits_minutes,
    minutes: scenario.total_minutes ?? null,
    status: scenario.status,
    registered: scenario.registered,
    availableTo: availableTo(scenario),
    noAfScore: scenario.tasks.some((task) => task.label_only_dimensions.includes("adaptive_flexibility")),
    statusDecision: scenario.slug ? STATUS_DECISIONS[scenario.slug] : undefined,
  }
}

export function ScenarioLibraryBody({ session }: { session: ActiveOperatorSession }) {
  const scenarios = useOperatorQuery(session, ["scenarios"], (signal) => fetchOperatorScenarios(session.token, signal))
  if (scenarios.isPending) return <OperatorLoading label="Loading scenarios" />
  if (scenarios.isError) {
    return <OperatorReadError title="Couldn't load scenarios" error={scenarios.error} message={writeErrorMessage(scenarios.error)} onRetry={() => void scenarios.refetch()} />
  }
  return (
    <ScenarioLibrary
      scenarios={scenarios.data.items.map((scenario) => ({
        ...scenarioSummary(scenario),
        organizationNames: scenario.organizations.map((org) => org.name),
      }))}
    />
  )
}

export function ScenarioDetailBody({
  session,
  scenarioId,
  orgHostBase,
}: {
  session: ActiveOperatorSession
  scenarioId: string
  orgHostBase: string
}) {
  const scenario = useOperatorQuery(session, ["scenario", scenarioId], (signal) => fetchOperatorScenario(session.token, scenarioId, signal))
  if (scenario.isPending) return <OperatorLoading label="Loading scenario" />
  if (scenario.isError) {
    return <OperatorReadError title="Couldn't load the scenario" error={scenario.error} message={writeErrorMessage(scenario.error)} onRetry={() => void scenario.refetch()} />
  }
  const data = scenario.data
  return (
    <ScenarioDetail
      scenario={scenarioSummary(data)}
      libraryHref={SCENARIOS_HREF}
      organizations={data.organizations.map((org) => ({
        id: org.organization_id,
        name: org.name,
        host: `${org.slug}.${orgHostBase}`,
        href: organizationHref(org.organization_id),
        linksIssued: org.links_issued,
      }))}
      actions={<ScenarioActions session={session} scenario={data} />}
      panel={
        // Remount on a saved change so the form starts from the stored registration.
        <ScenarioRegistration
          key={[data.slug, data.availability, data.organization_id].join(" ")}
          session={session}
          scenario={data}
        />
      }
    />
  )
}

/** Preview as employee, and Retire (after a confirm) while the scenario is published. */
function ScenarioActions({ session, scenario }: { session: ActiveOperatorSession; scenario: ScenarioRead }) {
  const queryClient = useQueryClient()
  const [confirmRetire, setConfirmRetire] = useState(false)
  const [retire, setRetire] = useState<{ pending: boolean; error: string | null }>({ pending: false, error: null })
  const [preview, setPreview] = useState<{ pending: boolean; error: string | null }>({ pending: false, error: null })

  async function onPreview() {
    // Open the tab inside the click, so the browser does not block it; it navigates once the session exists.
    const tab = window.open("", "_blank")
    if (!tab) {
      setPreview({ pending: false, error: "Allow pop-ups for this site to open the preview." })
      return
    }
    tab.opener = null
    setPreview({ pending: true, error: null })
    try {
      const { session_start_url: start } = await startOperatorScenarioPreview(session.token, scenario.id)
      tab.location.href = new URL(start, window.location.origin).toString()
      setPreview({ pending: false, error: null })
    } catch (error) {
      tab.close()
      if (error instanceof OperatorApiError && error.status === 401) session.onSessionExpired()
      setPreview({ pending: false, error: writeErrorMessage(error) })
    }
  }

  async function onRetire() {
    setRetire({ pending: true, error: null })
    try {
      await retireOperatorScenario(session.token, scenario.id)
      setRetire({ pending: false, error: null })
      setConfirmRetire(false)
      // Retired scenarios leave every organization's Add scenario options.
      void queryClient.invalidateQueries({ queryKey: [...OPERATOR_QUERY_KEY, "scenario"] })
      void queryClient.invalidateQueries({ queryKey: [...OPERATOR_QUERY_KEY, "scenarios"] })
      void queryClient.invalidateQueries({ queryKey: [...OPERATOR_QUERY_KEY, "organization"] })
    } catch (error) {
      if (error instanceof OperatorApiError && error.status === 401) session.onSessionExpired()
      setRetire({ pending: false, error: writeErrorMessage(error) })
    }
  }

  return (
    <>
      <PendingButton type="button" variant="neutral" size="portal" pending={preview.pending} onClick={() => void onPreview()}>
        {preview.pending ? null : <EyeIcon aria-hidden="true" />}
        Preview as employee
      </PendingButton>
      {scenario.status === "published" ? (
        <Button
          type="button"
          variant="neutral"
          size="portal"
          onClick={() => {
            setRetire({ pending: false, error: null })
            setConfirmRetire(true)
          }}
        >
          Retire
        </Button>
      ) : null}
      {preview.error ? <FieldError alert>{preview.error}</FieldError> : null}
      <PortalDialog open={confirmRetire} onOpenChange={setConfirmRetire} locked={retire.pending}>
        <PortalDialogForm
          title="Retire scenario"
          locked={retire.pending}
          onSubmit={() => void onRetire()}
          footer={
            <>
              <DialogCancelButton />
              <PendingButton variant="primary" size="portal" pending={retire.pending}>
                Retire
              </PendingButton>
            </>
          }
        >
          {retire.error ? <FieldError alert>{retire.error}</FieldError> : null}
        </PortalDialogForm>
      </PortalDialog>
    </>
  )
}

/** Every organization, for the "One organization" choice; pages through the fan-out. */
async function fetchAllOrganizations(token: string, signal: AbortSignal) {
  const organizations: { id: string; name: string }[] = []
  for (let offset = 0; ; ) {
    const page = await fetchOperatorOrganizations(token, { offset, limit: OPERATOR_ORG_MAX_LIMIT }, signal)
    organizations.push(...page.items.map((org) => ({ id: org.organization_id, name: org.name })))
    offset += page.items.length
    if (page.items.length === 0 || offset >= page.total) return organizations
  }
}

function ScenarioRegistration({ session, scenario }: { session: ActiveOperatorSession; scenario: ScenarioRead }) {
  const queryClient = useQueryClient()
  const organizations = useOperatorQuery(session, ["organization-options"], (signal) => fetchAllOrganizations(session.token, signal))
  const [state, setState] = useState<{ pending: boolean; error: string | null }>({ pending: false, error: null })

  async function onRegister(input: ScenarioRegistrationInput) {
    setState({ pending: true, error: null })
    try {
      await registerOperatorScenario(session.token, scenario.id, {
        slug: input.slug,
        availability: input.availability,
        organization_id: input.organizationId,
      })
      setState({ pending: false, error: null })
      // Availability changes the library list and every organization's Add scenario options.
      void queryClient.invalidateQueries({ queryKey: [...OPERATOR_QUERY_KEY, "scenario"] })
      void queryClient.invalidateQueries({ queryKey: [...OPERATOR_QUERY_KEY, "scenarios"] })
      void queryClient.invalidateQueries({ queryKey: [...OPERATOR_QUERY_KEY, "organization"] })
    } catch (error) {
      if (error instanceof OperatorApiError && error.status === 401) session.onSessionExpired()
      setState({ pending: false, error: writeErrorMessage(error) })
    }
  }

  return (
    <ScenarioAvailabilityPanel
      registered={scenario.registered}
      initialSlug={scenario.slug}
      initialAvailability={scenario.availability}
      initialOrganizationId={scenario.organization_id}
      organizations={organizations.data ?? []}
      organizationsError={organizations.isError ? operatorErrorMessage(organizations.error) : undefined}
      pending={state.pending}
      error={state.error ?? undefined}
      onRegister={(input) => void onRegister(input)}
    />
  )
}

/** Options for the Add scenario picker: drafts and assigned scenarios stay listed but disabled. */
function AddScenario({
  session,
  organizationId,
  onClose,
  onAdded,
}: {
  session: ActiveOperatorSession
  organizationId: string
  onClose: () => void
  onAdded: () => void
}) {
  const options = useOperatorQuery(session, ["organization", organizationId, "scenario-options"], (signal) =>
    fetchOperatorScenarioOptions(session.token, organizationId, signal),
  )
  const [state, setState] = useState<{ pending: boolean; error: string | null }>({ pending: false, error: null })
  // One Idempotency-Key per attempt; a retry of the same scenario and arm reuses it.
  const attempt = useRef<{ scenarioId: string; arm: ScenarioArm; key: string } | null>(null)

  async function onSubmit(scenarioId: string, arm: ScenarioArm) {
    const previous = attempt.current
    const current =
      previous?.scenarioId === scenarioId &&
      previous.arm.conditionAssignment === arm.conditionAssignment &&
      previous.arm.feedbackCondition === arm.feedbackCondition
        ? previous
        : { scenarioId, arm, key: crypto.randomUUID() }
    attempt.current = current
    setState({ pending: true, error: null })
    try {
      await assignOperatorScenario(session.token, organizationId, scenarioId, arm, current.key)
      onAdded()
    } catch (error) {
      if (error instanceof OperatorApiError && error.status === 401) session.onSessionExpired()
      if (isReusedKey(error)) attempt.current = null
      setState({ pending: false, error: isReusedKey(error) ? "Try adding the scenario again." : writeErrorMessage(error) })
    }
  }

  let error = state.error ?? undefined
  let scenarios: PickerScenario[] = []
  if (options.isError) error = operatorErrorMessage(options.error)
  else if (options.data) {
    scenarios = options.data.items.map((scenario) => ({
      id: scenario.id,
      name: scenario.name,
      taskCount: scenario.task_count,
      minutes: scenario.total_minutes ?? null,
      status: scenario.status,
      assigned: scenario.already_assigned,
    }))
  }
  return (
    <AddScenarioDialog
      open
      onOpenChange={(open) => {
        if (!open) onClose()
      }}
      scenarios={scenarios}
      loading={options.isPending}
      pending={state.pending}
      error={error}
      onSubmit={(scenarioId, arm) => void onSubmit(scenarioId, arm)}
    />
  )
}

const withId = (ids: ReadonlySet<string>, id: string): ReadonlySet<string> => new Set(ids).add(id)
function withoutId(ids: ReadonlySet<string>, id: string): ReadonlySet<string> {
  const next = new Set(ids)
  next.delete(id)
  return next
}

type PickedFile = UploadCsvFile & { file: File; error: string | null }

async function readPicked(file: File, emailDomain: string | null): Promise<PickedFile> {
  let text: string
  try {
    text = await file.text()
  } catch {
    return { file, name: file.name, rows: 0, skipped: 0, error: "The file could not be read." }
  }
  const preview = previewEmployeeCsv(text, emailDomain)
  return "error" in preview
    ? { file, name: file.name, rows: 0, skipped: 0, error: preview.error }
    : { file, name: file.name, ...preview, error: null }
}

/**
 * Assigned scenarios (with Add scenario and Remove), then `staff`, then
 * Employees (Upload CSV, links.csv), in the mock's order.
 */
export function OrgScenarioSections({
  session,
  organizationId,
  emailDomain,
  staff,
}: {
  session: ActiveOperatorSession
  organizationId: string
  emailDomain: string | null
  staff: ReactNode
}) {
  const queryClient = useQueryClient()
  const assigned = useOperatorQuery(session, ["organization", organizationId, "scenarios"], (signal) =>
    fetchOperatorAssignedScenarios(session.token, organizationId, signal),
  )
  const uploads = useOperatorQuery(session, ["organization", organizationId, "uploads"], (signal) =>
    fetchOperatorEmployeeUploads(session.token, organizationId, signal),
  )
  const [adding, setAdding] = useState(false)
  // Per row, so a second row's action never re-enables a row still running.
  const [removing, setRemoving] = useState<ReadonlySet<string>>(() => new Set())
  const [downloading, setDownloading] = useState<ReadonlySet<string>>(() => new Set())
  const [actionError, setActionError] = useState<string | null>(null)
  const [picked, setPicked] = useState<PickedFile | null>(null)
  const [upload, setUpload] = useState<{ pending: boolean; error: string | null }>({ pending: false, error: null })
  const uploadAttempt = useRef<{ file: File; scenarioId: string; key: string } | null>(null)
  const filePicker = useRef<HTMLInputElement>(null)

  // Assignments change the org, its uploads' scenario choices and the library's "Organizations" column.
  function invalidate() {
    void queryClient.invalidateQueries({ queryKey: [...OPERATOR_QUERY_KEY, "organization", organizationId] })
    void queryClient.invalidateQueries({ queryKey: [...OPERATOR_QUERY_KEY, "scenarios"] })
    void queryClient.invalidateQueries({ queryKey: [...OPERATOR_QUERY_KEY, "scenario"] })
  }

  function fail(error: unknown) {
    if (error instanceof OperatorApiError && error.status === 401) session.onSessionExpired()
    return writeErrorMessage(error)
  }

  async function onRemove(scenarioId: string) {
    setRemoving((current) => withId(current, scenarioId))
    setActionError(null)
    try {
      await removeOperatorScenario(session.token, organizationId, scenarioId)
      invalidate()
      setRemoving((current) => withoutId(current, scenarioId))
    } catch (error) {
      setRemoving((current) => withoutId(current, scenarioId))
      setActionError(fail(error))
      // Someone else removed it: show the current list.
      if (error instanceof OperatorApiError && error.errorCode === "scenario_assignment_not_found") invalidate()
    }
  }

  async function onPick(file: File) {
    setUpload({ pending: false, error: null })
    setPicked(await readPicked(file, emailDomain))
  }

  async function onUpload(scenarioId: string) {
    if (!picked) return
    if (picked.error) {
      setUpload({ pending: false, error: picked.error })
      return
    }
    // One Idempotency-Key per attempt; a retry of the same file and scenario reuses it.
    const previous = uploadAttempt.current
    const current =
      previous && previous.file === picked.file && previous.scenarioId === scenarioId
        ? previous
        : { file: picked.file, scenarioId, key: crypto.randomUUID() }
    uploadAttempt.current = current
    setUpload({ pending: true, error: null })
    try {
      await uploadOperatorEmployees(session.token, organizationId, { scenarioId, file: picked.file }, current.key)
      invalidate()
      setPicked(null)
      setUpload({ pending: false, error: null })
    } catch (error) {
      if (isReusedKey(error)) uploadAttempt.current = null
      setUpload({ pending: false, error: isReusedKey(error) ? "Upload failed. Try again." : fail(error) })
    }
  }

  async function onDownload(batchId: string) {
    setDownloading((current) => withId(current, batchId))
    setActionError(null)
    try {
      const blob = await downloadOperatorEmployeeLinks(session.token, organizationId, batchId)
      const objectUrl = URL.createObjectURL(blob)
      const anchor = document.createElement("a")
      anchor.href = objectUrl
      anchor.download = "links.csv"
      anchor.click()
      URL.revokeObjectURL(objectUrl)
      setDownloading((current) => withoutId(current, batchId))
    } catch (error) {
      setDownloading((current) => withoutId(current, batchId))
      setActionError(fail(error))
    }
  }

  const assignedItems = assigned.data?.items ?? []
  const batches: UploadBatchRow[] = (uploads.data?.items ?? []).map((batch) => ({
    id: batch.id,
    fileName: batch.file_name,
    scenario: { name: batch.scenario_name, href: scenarioHref(batch.scenario_id) },
    uploaded: formatDate(batch.created_at),
    uploadedBy: batch.uploaded_by,
    links: batch.links_issued,
    skipped: batch.skipped_duplicate_count + batch.skipped_other_domain_count,
  }))

  return (
    <>
      {actionError ? <Notice>{actionError}</Notice> : null}
      {assigned.isPending ? (
        <OperatorLoading label="Loading assigned scenarios" />
      ) : assigned.isError ? (
        <Notice>{operatorErrorMessage(assigned.error)}</Notice>
      ) : (
        <AssignedScenariosSection
          scenarios={assignedItems.map((scenario) => ({
            id: scenario.scenario_id,
            name: scenario.scenario_name,
            href: scenarioHref(scenario.scenario_id),
            arm: runArmSummary(scenario),
            taskCount: scenario.task_count,
            minutes: scenario.total_minutes ?? null,
            linksIssued: scenario.links_issued,
          }))}
          onAdd={() => setAdding(true)}
          onRemove={(scenarioId) => void onRemove(scenarioId)}
          removingScenarioIds={removing}
        />
      )}
      {staff}
      {uploads.isPending ? (
        <OperatorLoading label="Loading uploads" />
      ) : uploads.isError ? (
        <Notice>{operatorErrorMessage(uploads.error)}</Notice>
      ) : (
        <EmployeesSection
          emailDomain={emailDomain}
          batches={batches}
          onUpload={() => filePicker.current?.click()}
          onFileDrop={(file) => void onPick(file)}
          onDownloadLinks={(batchId) => void onDownload(batchId)}
          downloadingBatchIds={downloading}
        />
      )}
      <Input
        ref={filePicker}
        type="file"
        accept=".csv,text/csv"
        tabIndex={-1}
        aria-hidden="true"
        className="hidden"
        data-testid="employee-csv-input"
        onChange={(event) => {
          const file = event.target.files?.[0]
          event.target.value = ""
          if (file) void onPick(file)
        }}
      />
      {adding ? (
        <AddScenario
          session={session}
          organizationId={organizationId}
          onClose={() => setAdding(false)}
          onAdded={() => {
            invalidate()
            setAdding(false)
          }}
        />
      ) : null}
      <UploadCsvDialog
        open={picked !== null}
        onOpenChange={(open) => {
          if (!open) setPicked(null)
        }}
        file={picked ?? { name: "", rows: 0, skipped: 0 }}
        scenarios={assignedItems.map((scenario) => ({
          id: scenario.scenario_id,
          name: scenario.scenario_name,
          taskCount: scenario.task_count,
          minutes: scenario.total_minutes ?? null,
          status: "published",
        }))}
        pending={upload.pending}
        error={upload.error ?? picked?.error ?? undefined}
        onReplaceFile={(file) => void onPick(file)}
        onSubmit={(scenarioId) => void onUpload(scenarioId)}
      />
    </>
  )
}
