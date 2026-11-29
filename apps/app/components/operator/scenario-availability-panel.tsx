"use client"

import { useState, type FormEvent } from "react"

import { FieldError, PendingButton, PortalField, portalInputClassName } from "@/components/portal/portal-form"
import { SectionTitle } from "@/components/portal/portal-page"
import { Card } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group"
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { cn } from "@/lib/utils"

export type ScenarioAvailability = "all" | "restricted"

export interface ScenarioRegistrationInput {
  slug: string
  availability: ScenarioAvailability
  /** Set only for "restricted". */
  organizationId: string | null
}

export interface ScenarioAvailabilityPanelProps {
  registered: boolean
  /** The stored registration; the form starts from it and is remounted after a save. */
  initialSlug: string | null
  initialAvailability: ScenarioAvailability | null
  initialOrganizationId: string | null
  organizations: { id: string; name: string }[]
  /** The organization list failed to load. */
  organizationsError?: string
  pending?: boolean
  /** Server-side failure detail. */
  error?: string
  onRegister: (input: ScenarioRegistrationInput) => void
}

// Same rule as the registration API (ScenarioRegistrationRequest.slug).
const SLUG_PATTERN = /^[a-z0-9]+(?:-[a-z0-9]+)*$/
const SLUG_MAX_LENGTH = 120

const AVAILABILITY_OPTIONS: { value: ScenarioAvailability; label: string }[] = [
  { value: "all", label: "All organizations" },
  { value: "restricted", label: "One organization" },
]

function validate(input: ScenarioRegistrationInput): string | null {
  if (!SLUG_PATTERN.test(input.slug) || input.slug.length > SLUG_MAX_LENGTH) {
    return "Use lowercase letters, numbers and single hyphens."
  }
  if (input.availability === "restricted" && !input.organizationId) return "Select an organization."
  return null
}

/** Scenario detail side panel (approved variant B): Scenario ID, availability and Register. Publishing stays a script step. */
export function ScenarioAvailabilityPanel({
  registered,
  initialSlug,
  initialAvailability,
  initialOrganizationId,
  organizations,
  organizationsError,
  pending = false,
  error,
  onRegister,
}: ScenarioAvailabilityPanelProps) {
  const [slug, setSlug] = useState(initialSlug ?? "")
  const [availability, setAvailability] = useState<ScenarioAvailability>(initialAvailability ?? "all")
  const [organizationId, setOrganizationId] = useState<string | null>(initialOrganizationId)
  const [invalid, setInvalid] = useState<string | null>(null)
  const message = invalid ?? error

  function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const input = {
      slug: slug.trim(),
      availability,
      organizationId: availability === "restricted" ? organizationId : null,
    }
    const problem = validate(input)
    setInvalid(problem)
    if (!problem) onRegister(input)
  }

  return (
    <aside aria-labelledby="availability-heading" className="min-w-0">
      <Card size="portal" className="gap-4 p-4">
        <SectionTitle id="availability-heading">Availability</SectionTitle>
        <form className="flex flex-col gap-4" onSubmit={onSubmit} noValidate>
          <PortalField label="Scenario ID" htmlFor="scenario-slug">
            <Input
              id="scenario-slug"
              autoComplete="off"
              spellCheck={false}
              value={slug}
              disabled={pending}
              className={cn(portalInputClassName, "font-mono text-portal-small")}
              onChange={(event) => setSlug(event.target.value)}
            />
          </PortalField>
          <fieldset className="m-0 flex min-w-0 flex-col gap-2.5 border-0 p-0">
            <legend className="mb-1.5 p-0 text-portal-small font-medium text-[var(--color-label)]">Available to</legend>
            <RadioGroup
              aria-label="Available to"
              value={availability}
              disabled={pending}
              onValueChange={(next) => setAvailability(next as ScenarioAvailability)}
              className="flex flex-col gap-2.5"
            >
              {AVAILABILITY_OPTIONS.map((option) => (
                // The label wraps its radio, so the control is associated.
                // react-doctor-disable-next-line react-doctor/label-has-associated-control
                <label key={option.value} className="flex cursor-pointer items-center gap-2.5 text-[var(--color-heading)]">
                  <RadioGroupItem value={option.value} className="size-[18px] border-[var(--color-border-control)]" />
                  {option.label}
                </label>
              ))}
            </RadioGroup>
            {availability === "restricted" ? (
              <div className="pl-7">
                <Select
                  value={organizationId}
                  items={organizations.map((org) => ({ value: org.id, label: org.name }))}
                  disabled={pending}
                  onValueChange={(value) => setOrganizationId(value as string | null)}
                >
                  <SelectTrigger aria-label="Organization" size="portal" className="h-8 w-full text-portal-small">
                    <SelectValue placeholder="Select an organization" />
                  </SelectTrigger>
                  <SelectContent>
                    {organizations.map((org) => (
                      <SelectItem key={org.id} value={org.id}>
                        {org.name}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
            ) : null}
            {availability === "restricted" && organizationsError ? <FieldError>{organizationsError}</FieldError> : null}
          </fieldset>
          {message ? <FieldError alert>{message}</FieldError> : null}
          <div className="flex flex-wrap items-center gap-2">
            <PendingButton variant="primary" size="portal" pending={pending}>
              {registered ? "Save" : "Register"}
            </PendingButton>
          </div>
        </form>
      </Card>
    </aside>
  )
}
