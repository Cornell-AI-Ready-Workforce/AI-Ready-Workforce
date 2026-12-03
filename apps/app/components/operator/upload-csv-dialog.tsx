"use client"

import { useRef, useState } from "react"
import { FileIcon } from "lucide-react"

import { ScenarioPicker, type PickerScenario } from "@/components/operator/scenario-picker"
import { DialogCancelButton, PortalDialog, PortalDialogForm } from "@/components/portal/portal-dialog"
import { FieldError } from "@/components/portal/portal-form"
import { formatCount } from "@/components/portal/portal-format"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Spinner } from "@/components/ui/spinner"

export interface UploadCsvFile {
  name: string
  /** Valid rows (one link each). */
  rows: number
  skipped: number
}

export interface UploadCsvDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  file: UploadCsvFile
  /** Only the scenarios assigned to the organization. */
  scenarios: PickerScenario[]
  /** Link creation is running. */
  pending?: boolean
  /** A picked replacement file is still being read. */
  readingFile?: boolean
  /** Parse or server failure detail. */
  error?: string
  onReplaceFile: (file: File) => void
  onSubmit: (scenarioId: string) => void
}

/** "Upload CSV" dialog: file line, assigned-scenario picker, Create links. */
export function UploadCsvDialog({ open, onOpenChange, ...formProps }: UploadCsvDialogProps) {
  return (
    <PortalDialog open={open} onOpenChange={onOpenChange} locked={formProps.pending}>
      <UploadCsvForm {...formProps} />
    </PortalDialog>
  )
}

function UploadCsvForm({
  file,
  scenarios,
  pending = false,
  readingFile = false,
  error,
  onReplaceFile,
  onSubmit,
}: Omit<UploadCsvDialogProps, "open" | "onOpenChange">) {
  const [selected, setSelected] = useState<string | null>(null)
  const [missing, setMissing] = useState(false)
  const fileInput = useRef<HTMLInputElement>(null)
  const message = missing ? "Select a scenario." : error

  return (
    <PortalDialogForm
      title="Upload CSV"
      locked={pending}
      onSubmit={() => {
        if (selected) onSubmit(selected)
        else setMissing(true)
      }}
      footer={
        pending ? (
          <span role="status" className="inline-flex items-center gap-2 font-medium text-[var(--color-accent)]">
            <Spinner aria-hidden="true" />
            Creating links…
          </span>
        ) : (
          <>
            <DialogCancelButton />
            <Button type="submit" variant="primary" size="portal" disabled={readingFile}>
              Create links
            </Button>
          </>
        )
      }
    >
      <div className="flex min-w-0 flex-col gap-1.5">
        <span className="text-portal-small font-medium text-[var(--color-label)]">File</span>
        <div className="flex flex-wrap items-center gap-2.5 rounded-[var(--radius-card)] border border-dashed border-[var(--color-border-strong)] bg-[var(--color-surface-subtle)] px-3.5 py-3">
          <FileIcon aria-hidden="true" className="size-4" />
          <span className="min-w-0 flex-[1_1_160px] font-mono text-[14px] [overflow-wrap:anywhere] text-[var(--color-heading)]">
            {file.name}
          </span>
          <span className="text-portal-small tabular-nums text-[var(--color-body)]">
            {formatCount(file.rows)} rows{file.skipped ? ` · ${file.skipped} skipped` : ""}
          </span>
          <Button variant="neutral" size="portal-sm" disabled={pending} onClick={() => fileInput.current?.click()}>
            Replace
          </Button>
          <Input
            ref={fileInput}
            type="file"
            accept=".csv,text/csv"
            tabIndex={-1}
            aria-hidden="true"
            className="hidden"
            onChange={(event) => {
              const picked = event.target.files?.[0]
              if (picked) onReplaceFile(picked)
              event.target.value = ""
            }}
          />
        </div>
      </div>
      <ScenarioPicker
        scenarios={scenarios}
        value={selected}
        onValueChange={(id) => {
          setSelected(id)
          setMissing(false)
        }}
      />
      {message ? <FieldError alert>{message}</FieldError> : null}
    </PortalDialogForm>
  )
}
