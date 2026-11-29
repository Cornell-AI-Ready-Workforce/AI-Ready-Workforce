/**
 * WCAG 2.1 AA axe scan of the app's *rendered React* UI primitives.
 *
 * The sample-assessments gate scans static HTML files; this one renders the
 * real shadcn/ui primitives the app is built from (Button, Input + Label,
 * Badge, Alert, Card) with @testing-library/react and runs axe over the live
 * DOM, failing on serious/critical violations. It locks in accessible usage of
 * the component library so a regression (an unlabeled control, a broken
 * landmark) trips the gate.
 *
 * As in the sample scan, jsdom has no layout engine so `color-contrast` is
 * disabled here — contrast is enforced separately by design-token-contrast.test.ts.
 */

import { afterEach, describe, expect, it } from "vitest"
import axe from "axe-core"
import { cleanup, render } from "@testing-library/react"

import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"

const LAYOUT_ONLY_RULES = ["color-contrast"]

function AccessibleSurface() {
  return (
    <main>
      <h1>Reviewer console</h1>
      <Card>
        <CardHeader>
          <CardTitle>Submission review</CardTitle>
        </CardHeader>
        <CardContent>
          <Badge>Open</Badge>
          <div>
            <Label htmlFor="reviewer-note">Reviewer note</Label>
            <Input id="reviewer-note" name="reviewer-note" placeholder="Rationale" />
          </div>
          <Alert>
            <AlertTitle>Heads up</AlertTitle>
            <AlertDescription>This submission was flagged for review.</AlertDescription>
          </Alert>
          <Button>Resolve</Button>
        </CardContent>
      </Card>
    </main>
  )
}

describe("rendered React UI primitives accessibility", () => {
  afterEach(() => cleanup())

  it("an accessible composition of the primitives has no serious/critical axe violations", async () => {
    const { container } = render(<AccessibleSurface />)

    const results = await axe.run(container, {
      runOnly: { type: "tag", values: ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"] },
      rules: Object.fromEntries(LAYOUT_ONLY_RULES.map((id) => [id, { enabled: false }])),
      resultTypes: ["violations"],
    })

    const blocking = results.violations.filter(
      (violation) => violation.impact === "serious" || violation.impact === "critical",
    )
    const summary = blocking
      .map((v) => `- [${v.impact}] ${v.id}: ${v.help} (${v.nodes.length} nodes)`)
      .join("\n")
    expect(blocking, `axe violations:\n${summary}`).toHaveLength(0)
  })
})
