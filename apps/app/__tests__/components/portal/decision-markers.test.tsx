import { render, screen } from "@testing-library/react"
import { type ReactElement } from "react"
import { describe, expect, it, vi } from "vitest"

import {
  AssignedScenariosSection,
  EmployeesSection,
  OrgStaffSection,
} from "@/components/operator/ops-organization-detail"
import { ScenarioDetail, ScenarioLibrary, type ScenarioSummary } from "@/components/operator/scenario-library"
import { DashboardBreakdown } from "@/components/portal/dashboard-breakdown"
import { DashboardHeader } from "@/components/portal/dashboard-header"
import { EmployeeInvalidLinkPage, EmployeeStartPage } from "@/components/portal/employee-link-pages"
import { EmployerTeam } from "@/components/portal/employer-team"
import { StatStrip } from "@/components/portal/stat-strip"

// Every `?` keeps its round-3 mock tip verbatim (open product decisions).
function markers(ui: ReactElement): string[] {
  render(ui)
  return screen
    .queryAllByRole("button", { name: /^Open decision: / })
    .map((marker) => marker.getAttribute("aria-label")?.replace("Open decision: ", "") ?? "")
}

const AF_MOVES =
  "Open: the AI Fluency Scorer gives no Adaptive Flexibility score. It gives the change since Task 1."

const FOUR_D = ["delegation", "description", "discernment", "diligence"]

const RD3: ScenarioSummary = {
  id: "3f0c6a2e-8c1b-4d4e-9a57-1b2c3d4e5f60",
  scenarioId: "ai-fluency-recovery-day-v3",
  name: "Recovery Day v3",
  href: "/operator/scenarios/3f0c6a2e-8c1b-4d4e-9a57-1b2c3d4e5f60",
  taskMinutes: [30, 30],
  minutes: 60,
  status: "published",
  registered: true,
  availableTo: "All organizations",
  taskDimensions: [FOUR_D, FOUR_D],
  noAfScore: true,
  statusDecision: "Open: v3 is a draft in the repo today (pack review open). Shown as Published for this mock.",
}

const staffProps = {
  members: [],
  emailDomain: "acme.example",
  addForm: null,
  onCancelAdd: vi.fn(),
  onSubmitAdd: vi.fn(),
  setupLink: { email: "priya.raman@acme.example", url: "https://acme.example/setup/abc", expires: "Oct 7, 2026, 2:20 PM UTC" },
  onDismissSetupLink: vi.fn(),
  onNewSetupLink: vi.fn(),
  onDisable: vi.fn(),
  onOpenAdd: vi.fn(),
}

describe("open-decision markers", () => {
  it("dashboard header: batch filter and range scope", () => {
    expect(
      markers(
        <DashboardHeader
          scenarios={[{ id: "rd3", name: "Recovery Day v3" }]}
          group="all"
          onGroupChange={vi.fn()}
          range={30}
          onRangeChange={vi.fn()}
          from="Sep 1"
          to="Sep 30"
          scenarioName={null}
        />,
      ),
    ).toEqual([
      "Open: whether employers can filter the dashboard by upload batch.",
      "Open: which numbers the range filters. Shown: completed, entered, chart and weeks; invited, rate and status use all time.",
    ])
  })

  it("stat strip: completion rate base and the Task 1 population", () => {
    expect(
      markers(
        <StatStrip
          invited={260}
          batchCount={3}
          enteredInRange={180}
          enteredAllTime={200}
          completedAllTime={148}
          completedInRange={120}
          medianTime={{ minutes: 39, lowerQuartile: 31, upperQuartile: 52 }}
          averageScore={{ kind: "single", task1: 3.0, task2: 3.4, change: 0.4, bothCount: 120 }}
          minGroupSize={5}
          retiredScoreExcluded={0}
        />,
      ),
    ).toEqual([
      "Open: completion rate over invited (shown) or over entered.",
      "Open: Task 1 average over everyone who finished Task 1 (shown) or only people with both tasks.",
    ])
  })

  it("breakdown by dimension for a scenario with no Adaptive Flexibility score", () => {
    expect(
      markers(
        <DashboardBreakdown
          byDimension={{
            kind: "single",
            rows: [{ name: "Delegation", task1: 3.1, task2: 3.5, change: 0.4 }],
            adaptiveFlexibility: { kind: "no_score" },
            peopleScored: { task1: 128, task2: 120, both: 120 },
          }}
          byWeek={[]}
          skillSubset
        />,
      ),
    ).toEqual([
      "Open: one decimal (shown) or whole numbers.",
      "Open: Task 2 is a different task, so the change mixes skill change with task difficulty. It is not a feedback effect.",
      AF_MOVES,
      "Open: which numbers hide below 5 people. Shown: each task hides under 5 people with that task; the change hides under 5 with both tasks; counts and the daily chart stay visible.",
    ])
  })

  it("ops org detail: assigned scenarios, staff roles and setup link lifetime, employees", () => {
    expect(
      markers(
        <>
          <AssignedScenariosSection scenarios={[]} onAdd={vi.fn()} onRemove={vi.fn()} />
          <OrgStaffSection {...staffProps} />
          <EmployeesSection
            emailDomain="acme.example"
            batches={[]}
            onUpload={vi.fn()}
            onFileDrop={vi.fn()}
            onDownloadLinks={vi.fn()}
          />
        </>,
      ),
    ).toEqual([
      "Open: whether the arm can change after links are issued. Shown: it cannot.",
      "Open: whether a scenario with issued links can be removed, and what happens to those links.",
      "Open: setup link lifetime (7 days shown).",
      "Open: which roles exist and what Staff can do that Org admin cannot.",
      "Open: who uploads the list, ops or the employer.",
      "Open: whether employee emails must match @acme.example (skipped rows here are duplicates or other domains).",
      "Open: whether a repeat download returns the same links or issues new ones that replace them.",
    ])
  })

  it("employer Team: who may add teammates, and no roles marker", () => {
    expect(markers(<EmployerTeam {...staffProps} setupLink={null} />)).toEqual([
      "Open: whether org admins may add teammates themselves, or only ops admins can.",
    ])
  })

  it("scenario library: names, length, no-score Adaptive and the row's status decision", () => {
    expect(markers(<ScenarioLibrary scenarios={[{ ...RD3, organizationNames: ["Acme"] }]} />)).toEqual([
      "Open: display names. Recovery Day and Recovery Day v3 are working names; the manifest name is “Using data to plan an all-day staff event”.",
      "Open: length adds up the time limit of each task. Draft variants estimate 20–45 min per task.",
      AF_MOVES,
      RD3.statusDecision,
    ])
  })

  it("scenario detail: status decision and the no-score Adaptive Flexibility cell", () => {
    expect(markers(<ScenarioDetail scenario={RD3} libraryHref="/operator/scenarios" organizations={[]} actions={null} panel={null} />)).toEqual([
      RD3.statusDecision,
      AF_MOVES,
    ])
  })

  it("employee Start page: after-completion", () => {
    expect(markers(<EmployeeStartPage orgName="Acme" orgMark="Acme" startAction="/l/t1/start" />)).toEqual([
      "Open: what this link shows after the employee has completed (resume, done state, or invalid).",
    ])
  })

  it("invalid employee link: link expiry", () => {
    expect(markers(<EmployeeInvalidLinkPage orgName="Acme" orgMark="Acme" />)).toEqual([
      "Open: whether employee links expire, and after how long.",
    ])
  })
})
