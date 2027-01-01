import { cleanup, render, screen, within } from "@testing-library/react"
import { afterEach, expect, it, vi } from "vitest"

import { cutFileName } from "@/components/candidate/cowork/file-name-line"
import { RightRail } from "@/components/candidate/cowork/right-rail"
import type { CoworkArtifact } from "@/lib/aiw/cowork-workspace"

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

// Every character is 10 px wide, so a width allows width / 10 characters.
const measure = (text: string) => text.length * 10
const LONG_NAME = "AI review agents - first pass - Castellan Excavating.pdf"

it("keeps a name that fits, and the whole name when nothing is measured", () => {
  const unmeasured = vi.fn(measure)
  expect(cutFileName("Plan.pdf", measure, 200)).toBe("Plan.pdf")
  expect(cutFileName(LONG_NAME, unmeasured, 0)).toBe(LONG_NAME)
  expect(unmeasured).not.toHaveBeenCalled()
})

it("cuts in the middle and keeps the last word with its extension", () => {
  expect(cutFileName(LONG_NAME, measure, 300)).toBe("AI review agent…Excavating.pdf")
})

it("drops spaces and hyphens before the ellipsis", () => {
  expect(cutFileName(LONG_NAME, measure, 440)).toBe("AI review agents - first pass…Excavating.pdf")
})

it("keeps the last 12 characters when the name has no space or its last word is over 20 characters", () => {
  expect(cutFileName("Q3_workforce_plan_final_version.xlsx", measure, 250)).toBe("Q3_workforce…version.xlsx")
  expect(cutFileName("Board pack Q3_workforce_plan_final.xlsx", measure, 250)).toBe("Board pack Q…n_final.xlsx")
})

it("returns null when the ellipsis and the kept end do not fit", () => {
  expect(cutFileName(LONG_NAME, measure, 100)).toBeNull()
  expect(cutFileName("Budget.xlsx", measure, 80)).toBeNull()
})

it("cuts on whole characters and never splits an emoji", () => {
  // Each emoji counts as one character of 10 px.
  const byCharacter = (text: string) => Array.from(text).length * 10
  const name = "\u{1F4CA}".repeat(13) + ".xlsx"
  for (const width of [100, 160]) {
    const shown = cutFileName(name, byCharacter, width)
    expect(shown === null || !/\p{Cs}/u.test(shown)).toBe(true)
  }
  expect(cutFileName(name, byCharacter, 100)).toBeNull()
  expect(cutFileName(name, byCharacter, 160)).toBe("\u{1F4CA}".repeat(3) + "…" + "\u{1F4CA}".repeat(7) + ".xlsx")
})

const artifacts: CoworkArtifact[] = [
  { name: "outputs/Insurance review.html", ext: "html", updatedAt: "11:10 PM", href: "", artifactId: "out-1", status: "candidate_owned", revisionNumber: 2 },
  { name: `sources/${LONG_NAME}`, ext: "pdf", updatedAt: "11:05 PM", href: "", artifactId: "src-1", status: "source" },
  { name: "legacy.txt", ext: "txt", updatedAt: "11:00 PM", href: "", artifactId: "other-1", status: "archived", revisionNumber: 1 },
]

it("shows each rail row as the full name only, with no source, revision or time line", () => {
  render(<RightRail steps={[]} artifacts={artifacts} onArtifactOpen={vi.fn()} />)

  const rail = screen.getByRole("complementary", { name: "Files & activity" })
  expect(within(rail).getByRole("region", { name: "Outputs" })).toHaveTextContent(/^Outputs1Insurance review\.html$/)
  expect(within(rail).getByRole("region", { name: "Sources" })).toHaveTextContent(`Sources1${LONG_NAME}`)
  expect(within(rail).getByRole("region", { name: "Unclassified files" })).toHaveTextContent(/^Unclassified files1legacy\.txt$/)
  expect(within(rail).getByText(LONG_NAME)).toHaveAttribute("title", LONG_NAME)
  expect(within(rail).queryByText(/Read only|Revision|PM/)).toBeNull()
})

it("shows the cut name in the row and keeps the full name in its title and button name", () => {
  // The name line is 250 px wide; the probe measures 10 px per character.
  vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
    return { width: this.title ? 250 : (this.textContent?.length ?? 0) * 10 } as DOMRect
  })
  render(<RightRail steps={[]} artifacts={artifacts} onArtifactOpen={vi.fn()} />)

  const row = screen.getByRole("button", { name: `Open ${LONG_NAME}` })
  expect(row).toHaveTextContent(/^AI review…Excavating\.pdf$/)
  expect(within(row).getByTitle(LONG_NAME)).toBeInTheDocument()
  expect(screen.getByRole("button", { name: "Open Insurance review.html" })).toHaveTextContent(/^Insurance review\.html$/)
})

it("marks the row of the open file, and no row when no file is open (L787)", () => {
  const { rerender } = render(<RightRail steps={[]} artifacts={artifacts} openArtifactId="src-1" onArtifactOpen={vi.fn()} />)
  const current = () => screen.getAllByRole("button", { current: true }).map((row) => row.getAttribute("aria-label"))
  expect(current()).toEqual([`Open ${LONG_NAME}`])

  rerender(<RightRail steps={[]} artifacts={artifacts} openArtifactId="out-1" onArtifactOpen={vi.fn()} />)
  expect(current()).toEqual(["Open Insurance review.html"])

  rerender(<RightRail steps={[]} artifacts={artifacts} openArtifactId={null} onArtifactOpen={vi.fn()} />)
  expect(screen.queryAllByRole("button", { current: true })).toEqual([])
})

it("loads and cuts a name in a browser without Intl.Segmenter", async () => {
  const segmenter = Object.getOwnPropertyDescriptor(Intl, "Segmenter")!
  vi.resetModules()
  Reflect.deleteProperty(Intl, "Segmenter")
  try {
    const old = await import("@/components/candidate/cowork/file-name-line")
    expect(old.cutFileName(LONG_NAME, measure, 300)).toBe("AI review agent…Excavating.pdf")
  } finally {
    Object.defineProperty(Intl, "Segmenter", segmenter)
    vi.resetModules()
  }
})
