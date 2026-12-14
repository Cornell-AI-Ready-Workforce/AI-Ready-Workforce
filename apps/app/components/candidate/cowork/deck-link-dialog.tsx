"use client"

import { use, useId } from "react"

import { Button } from "@/components/ui/button"
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog"
import { Field, FieldError, FieldLabel } from "@/components/ui/field"
import { Input } from "@/components/ui/input"

import { WorkspacePausedContext } from "./workspace-paused"

export type LinkRequest = { elementId: string; range: Range; url: string; refused: boolean }

// Link asks for an http, https or mailto URL; anything else stays refused.
export function DeckLinkDialog({
  link,
  onUrl,
  onCancel,
  onConfirm,
}: {
  link: LinkRequest | null
  onUrl: (url: string) => void
  onCancel: () => void
  onConfirm: () => void
}) {
  const inputId = useId()
  const paused = use(WorkspacePausedContext)
  return (
    <Dialog open={link !== null && !paused} onOpenChange={(open) => (open ? undefined : onCancel())}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Link</DialogTitle>
        </DialogHeader>
        <form
          className="flex flex-col gap-4"
          onSubmit={(event) => {
            event.preventDefault()
            onConfirm()
          }}
        >
          <Field data-invalid={link?.refused || undefined}>
            <FieldLabel htmlFor={inputId}>URL</FieldLabel>
            <Input
              id={inputId}
              type="text"
              inputMode="url"
              autoComplete="off"
              aria-invalid={link?.refused || undefined}
              value={link?.url ?? ""}
              onChange={(event) => onUrl(event.target.value)}
            />
            {link?.refused ? <FieldError>Use an http, https or mailto link.</FieldError> : null}
          </Field>
          <DialogFooter>
            <Button type="button" variant="neutral" onClick={onCancel}>Cancel</Button>
            <Button type="submit" variant="dark">Add link</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
