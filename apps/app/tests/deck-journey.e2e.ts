import { type Browser, test } from "@e2e-dev/web"
import { type App, expect, type Locator, type Screen } from "e2e"
import { verifyEvidence } from "./support/evidence-readback"
import { checkOperationalTelemetry } from "./support/operational-telemetry"

import { openSeededSession, rateSelfAssessment, seedCandidateSession } from "./support/candidate-session"
const BACKFILLS = "Backfills: 6 roles open longer than 60 days"
// The smoke provider appends this sentence to the element the chip names.
const SMOKE_EDIT = "Smoke-provider draft update."
const SLIDE3_HEADING = "Headcount: 1,248 against a plan of 1,262"
// An edit without a chip changes the deck's first p or li: the title slide's subtitle.
const EDITED_SUBTITLE = `HR and Finance leadership review ${SMOKE_EDIT}`

// workforce_plan.html is an output_html_v1 file in the deck profile.
// The seeder imports deck-smoke into the scenario library and assigns it to AIW Demo.
// The stack's smoke provider answers the Assistant and scores the session.

// Both tests start here: a seeded candidate session and its deck Output.
async function openCandidateDeck(app: App, screen: Screen, browser: Browser) {
  const seeded = await seedCandidateSession(app.baseUrl, "post-tour", "ai_feedback", "examples/assessments/mint-manifests/deck-smoke/manifest.yaml")
  await openSeededSession(app, browser, seeded)
  const deckFile = screen.getByRole("button", "Open workforce_plan.html")
  await expect(deckFile.getByRole("image", "Deck")).toBeVisible()
  await deckFile.click()

  const viewer = screen.getByTestId("cowork-file-viewer")
  const preview = viewer.getByRole("group", "workforce_plan.html")
  await expect(viewer.getByRole("heading", "workforce_plan.html")).toBeVisible()
  await expect(viewer.getByText("Saved · revision 1")).toBeVisible()
  await expect(preview.getByRole("group", "Slide 1 of 6").getByRole("heading", "Q3 workforce plan")).toBeVisible()
  const filmstrip = preview.getByRole("group", "Slides")
  await expect(filmstrip.getByRole("button", /^Slide \d$/)).toHaveCount(6)

  await filmstrip.getByRole("button", "Slide 3").click()
  const slide3 = preview.getByRole("group", "Slide 3 of 6")
  await expect(slide3.getByRole("heading", SLIDE3_HEADING)).toBeVisible()
  // A list item takes no name from its text, so the bullets are found by their text.
  const bullet = (start: string) => slide3.getByRole("listitem").filter({ hasText: start })
  return { sessionId: seeded.sessionId, viewer, preview, slide3, bullet }
}

// A drag from the bullet's left padding to its right edge selects its one line of text.
async function selectText(browser: Browser, element: Locator) {
  const box = await element.boundingBox()
  if (!box) throw new Error("the element has no box on the canvas")
  await browser.mouse.move(box.x + 2, box.y + box.height / 2)
  await browser.mouse.down()
  await browser.mouse.move(box.x + box.width - 2, box.y + box.height / 2)
  await browser.mouse.up()
}

// Holds the next Assistant turn request until the returned release is called, so
// the candidate edits the deck while the turn is in flight, as with a slow model.
// Send saves a dirty deck first, so only an edit during a turn makes a draft
// that the Assistant's revision overtakes.
async function holdNextAssistantTurn(browser: Browser): Promise<() => void> {
  let release!: () => void
  const released = new Promise<void>((resolve) => {
    release = resolve
  })
  let held = false
  await browser.route(/\/workspace\/assistant\/turn$/, async (route) => {
    if (!held) {
      held = true
      await released
    }
    await route.continue()
  })
  return release
}

// Adds an element outside the output contract to the Backfills bullet on the canvas draft.
// Call it before an edit of another element: that edit marks the draft changed, so the
// check before Save reads the bullet again.
async function injectImage(browser: Browser): Promise<boolean> {
  return browser.evaluate(() => {
    const root = document.querySelector('[data-testid="output-page"]')?.shadowRoot
    const bullet = root?.querySelector('[data-id="s3-b2"]')
    bullet?.insertAdjacentHTML("beforeend", '<img src="https://example.test/x.png" alt="">')
    return Boolean(bullet)
  })
}

// Types at the end of an element's text on the canvas.
async function append(element: Locator, text: string) {
  await element.click()
  await element.press("End")
  await element.pressSequentially(text)
}

test(
  "a candidate edits the deck deliverable with the Assistant and in place, then submits the deck",
  { tags: ["smoke", "decks", "evidence"], timeout: 420_000 },
  async ({ app, screen, browser }) => {
    const { sessionId, viewer, preview, bullet } = await openCandidateDeck(app, screen, browser)

    // The real idle hint sends the platform suggestion through the message and
    // Assistant APIs. No Source is attached, so the smoke provider answers with
    // its hint and reads no Source; the deck does not change.
    const tryIt = screen.getByRole("button", "Try it")
    await expect(tryIt).toBeVisible({ timeout: 130_000 })
    const starterTurn = browser.waitForResponse(/\/workspace\/assistant\/turn$/, { timeout: 120_000 })
    await tryIt.click()
    const starterResponse = await starterTurn
    expect(starterResponse.status).toBe(201)
    const starter = await starterResponse.json<{ kind: string; outcome: string }>()
    expect(starter.kind).toBe("assistant_message")
    expect(starter.outcome).toBe("completed")
    await expect(viewer.getByText("Saved · revision 1")).toBeVisible()
    await app.screenshot("deck-starter-smoke-hint")

    // Select a bullet's text on slide 3 and add it to the chat.
    const backfills = bullet("Backfills:")
    await expect(backfills).toHaveText(BACKFILLS)
    await selectText(browser, backfills)
    await screen.getByRole("toolbar", "Selection").getByRole("button", "Add to chat").click()
    await expect(screen.getByRole("button", `Remove context from Q3 workforce plan: ${BACKFILLS}`)).toBeVisible()
    await expect(screen.getByText(`“${BACKFILLS}”`)).toBeVisible()

    // The Assistant's edit of the chip element lands on the canvas in place.
    const composer = screen.getByRole("textbox", "Ask the AI Assistant")
    await composer.fill("Update this bullet to name the department.")
    await composer.press("Enter")
    await expect(backfills).toHaveText(`${BACKFILLS} ${SMOKE_EDIT}`)
    await expect(viewer.getByText("Saved · revision 2")).toBeVisible()

    // An in-place edit of another bullet shows the Save row and saves a revision.
    const contractors = bullet("Contractors:")
    await append(contractors, " (agency staff)")
    await expect(viewer.getByText("Unsaved changes")).toBeVisible()
    await preview.getByRole("button", "Save (Ctrl+S or Cmd+S)").click()
    await expect(viewer.getByText("Saved · revision 3")).toBeVisible()
    await expect(contractors).toHaveText("Contractors: 84 FTE, down 12 from Q2 (agency staff)")

    await viewer.getByRole("button", "History").click()
    const revision3 = viewer.getByRole("region", "History").getByRole("listitem").filter({ hasText: "Revision 3" })
    await revision3.getByRole("button", "Revision details").click()
    await expect(revision3.getByText("Manual save")).toBeVisible()
    await viewer.getByRole("button", "History").click()

    // A draft edited during the Assistant's turn keeps its text when the turn's
    // revision lands, and Load latest is offered.
    const netChange = bullet("Net change:")
    const releaseTurn = await holdNextAssistantTurn(browser)
    await composer.fill("Update workforce_plan.html again.")
    await composer.press("Enter")
    await append(netChange, " after transfers")
    await expect(viewer.getByText("Unsaved changes")).toBeVisible()
    releaseTurn()
    const notice = screen.getByTestId("cowork-updated-notice")
    await expect(notice).toContainText("The assistant updated this file")
    await expect(netChange).toContainText("after transfers")
    await notice.getByRole("button", "Load latest").click()
    const latest = preview.getByRole("alert").filter({ hasText: "Latest saved version" })
    await expect(latest.getByRole("group", "Slide 1 of 6").getByText(EDITED_SUBTITLE)).toBeVisible()
    await latest.getByRole("button", "Load latest").click()
    await expect(viewer.getByText("Saved · revision 4")).toBeVisible()
    await expect(netChange).toHaveText("Net change: +21 FTE since 30 June (58 hires, 37 exits)")

    // Slide 3's speaker notes, in the notes editor of the editable deck.
    await viewer.getByRole("button", "Notes").click()
    await expect(preview.getByRole("region", "Notes").getByRole("textbox", "Notes")).toHaveValue(
      "Operations hiring ran two weeks behind plan because the Reno depot opened late. All six open backfills are in dispatch.",
    )

    // History expands the final content and its preceding revision. Returning
    // to the deck records the final-read view admitted by the scorer.
    await viewer.getByRole("button", "History").click()
    const finalDeck = viewer.getByRole("region", "History").getByRole("listitem").filter({ hasText: "Revision 4" })
    const deckViewed = browser.waitForResponse(/\/workspace\/artifacts\/[^/]+\/views$/)
    await finalDeck.getByRole("button", "View changes").click()
    expect((await deckViewed).status).toBe(204)
    await expect(finalDeck.getByRole("region", "Revision 4 changes").getByRole("group", "Slide 1 of 6").getByText(EDITED_SUBTITLE)).toBeVisible()
    const deckPreviewed = browser.waitForResponse(/\/workspace\/artifacts\/[^/]+\/views$/)
    await viewer.getByRole("button", "History").click()
    expect((await deckPreviewed).status).toBe(204)
    await preview.getByRole("group", "Slides").getByRole("button", "Slide 1").click()
    await expect(preview.getByRole("group", "Slide 1 of 6").getByText(EDITED_SUBTITLE)).toBeVisible()
    await expect(viewer.getByText("Saved · revision 4")).toBeVisible()
    // The wide deck view collapses the file navigator. Reveal it before
    // selecting the other submitted Output.
    await screen.getByRole("button", "Files").click()
    const files = screen.getByRole("complementary", "Files & activity")
    await expect(files).toBeVisible()
    const emailFile = files.getByRole("button", "Open decision_email.md")
    await expect(emailFile).toBeEnabled()
    await emailFile.click()
    await expect(viewer.getByRole("heading", "decision_email.md")).toBeVisible()
    await viewer.getByRole("button", "History").click()
    const finalEmail = viewer.getByRole("region", "History").getByRole("listitem").first()
    const emailViewed = browser.waitForResponse(/\/workspace\/artifacts\/[^/]+\/views$/)
    await finalEmail.getByRole("button", "View revision").click()
    expect((await emailViewed).status).toBe(204)
    await expect(finalEmail.getByRole("region", "Revision 1 changes")).toBeVisible()
    const emailPreviewed = browser.waitForResponse(/\/workspace\/artifacts\/[^/]+\/views$/)
    // A second press on History shows the email again; its API view mode is preview.
    await viewer.getByRole("button", "History").click()
    expect((await emailPreviewed).status).toBe(204)
    // The email is an output_html_v1 page (document_v1 retired, L697); its text draws in the page's shadow root.
    const emailWork = viewer.getByRole("group", "decision_email.md")
    await expect(emailWork.getByText("Q3 workforce decisions")).toBeVisible()
    await expect(emailWork.getByText(/Dispatch turnover is twice the company rate\./)).toBeVisible()
    await expect(viewer.getByText("Saved · revision 1")).toBeVisible()
    await app.screenshot("deck-final-email-review")

    await screen.getByRole("button", "Submit").click()
    await expect(screen.getByRole("alertdialog", "Submit your deliverables?")).toBeVisible()
    await screen.getByRole("button", "Submit now").click()
    await rateSelfAssessment(screen, 120_000)

    // Candidate feedback appears once the score job finishes.
    await expect(screen.getByRole("heading", /^How you worked with AI/)).toBeVisible({ timeout: 120_000 })
    await expect(screen.getByTestId("report-overview")).toContainText("/5 overall")
    await screen.getByRole("button", "Very").click()
    await screen.getByRole("button", "Submit").click()
    await expect(screen.getByRole("heading", "You’re all set")).toBeVisible()

    const evidence = await verifyEvidence(sessionId, {
      expectStarterPrompt: true,
      expectFinalView: true,
      expectDeck: true,
      expectedManualText: "(agency staff)",
      expectModelLinks: false,
    })
    await checkOperationalTelemetry(sessionId, evidence.jobs, {
      requireProvider: false,
      forbiddenValues: ["(agency staff)"],
    })
  },
)

test(
  "a candidate's deck draft: a refused save, Cancel, Save on send and on Add to chat, and the parallel-edit table",
  { timeout: 180_000 },
  async ({ app, screen, browser }) => {
    const { viewer, preview, slide3, bullet } = await openCandidateDeck(app, screen, browser)
    const slide3Heading = slide3.getByRole("heading", SLIDE3_HEADING)
    const contractors = bullet("Contractors:")
    const backfills = bullet("Backfills:")
    const bubble = screen.getByRole("toolbar", "Selection")
    const saveButton = preview.getByRole("button", "Save (Ctrl+S or Cmd+S)")
    // Cancel asks first (L635); Discard drops the draft.
    const discard = async () => {
      await preview.getByRole("button", "Cancel").click()
      await screen.getByRole("alertdialog", "Discard unsaved changes?").getByRole("button", "Discard").click()
    }

    // The client check refuses an element outside the output contract before any op is sent.
    expect(await injectImage(browser)).toBe(true)
    await append(contractors, " QA")
    await expect(viewer.getByText("Unsaved changes")).toBeVisible()
    await saveButton.click()
    await expect(preview.getByRole("alert")).toHaveText("This change can’t be saved. Cancel it and try again.")
    await discard()
    await expect(viewer.getByText("Unsaved changes")).toBeHidden()
    await expect(slide3Heading).toBeVisible()

    // Discard with the bubble open restores the saved text and keeps the slide on the canvas.
    await append(contractors, " QA")
    await selectText(browser, contractors)
    await expect(bubble.getByRole("button", "Bold")).toBeVisible()
    await discard()
    await expect(bubble).toBeHidden()
    await expect(slide3Heading).toBeVisible()
    await expect(contractors).toHaveText("Contractors: 84 FTE, down 12 from Q2")

    // Send saves the draft first: the revision is saved while the Assistant's turn is held.
    const composer = screen.getByRole("textbox", "Ask the AI Assistant")
    await append(backfills, " QA")
    await expect(viewer.getByText("Unsaved changes")).toBeVisible()
    let releaseTurn = await holdNextAssistantTurn(browser)
    await composer.fill("Update workforce_plan.html to name the department.")
    await composer.press("Enter")
    await expect(viewer.getByText("Saved · revision 2")).toBeVisible()
    await expect(screen.getByText("Update workforce_plan.html to name the department.")).toBeVisible()
    releaseTurn()
    await expect(viewer.getByText("Saved · revision 3")).toBeVisible()
    await expect(backfills).toHaveText(/QA$/)
    await expect(viewer.getByText("Unsaved changes")).toBeHidden()

    // Add to chat on an edited element saves it first; the chip quotes the saved text.
    await append(contractors, " QA")
    await selectText(browser, contractors)
    await bubble.getByRole("button", "Add to chat").click()
    await expect(viewer.getByText("Saved · revision 4")).toBeVisible()
    const contractorsChip = screen.getByRole("button", /^Remove context from .*: Contractors: .* QA$/)
    await expect(contractorsChip).toBeVisible()
    await expect(screen.getByText(/^“Contractors: .* QA”$/)).toBeVisible()

    // A refused save on send holds the message and its chip, and the Save row says why.
    expect(await injectImage(browser)).toBe(true)
    await append(bullet("Net change:"), " QA")
    await composer.fill("This message waits for the save.")
    await composer.press("Enter")
    await expect(preview.getByRole("alert")).toHaveText("This change can’t be saved. Cancel it and try again.")
    await expect(composer).toHaveValue("This message waits for the save.")
    await expect(contractorsChip).toBeVisible()
    await expect(viewer.getByText("Unsaved changes")).toBeVisible()
    await discard()
    await expect(viewer.getByText("Saved · revision 4")).toBeVisible()

    // The Assistant edits the chip's element while the candidate edits it during the turn;
    // Save meets the newer revision, and Return to editor lists the element in the table.
    releaseTurn = await holdNextAssistantTurn(browser)
    await composer.fill("Update this bullet to name the department.")
    await composer.press("Enter")
    await append(contractors, " again")
    await expect(viewer.getByText("Unsaved changes")).toBeVisible()
    releaseTurn()
    const notice = screen.getByTestId("cowork-updated-notice")
    await expect(notice).toContainText("The assistant updated this file")
    await expect(notice.getByRole("button", "Load latest")).toBeVisible()
    await expect(contractors).toHaveText(/QA again$/)
    await saveButton.click()
    const latest = preview.getByRole("alert").filter({ hasText: "Latest saved version" })
    await expect(latest.getByRole("button", "Load latest")).toBeVisible()
    await latest.getByRole("button", "Return to editor").click()
    const row = preview.getByRole("row").filter({ hasText: "Slide 3" })
    await expect(row.getByRole("cell").nth(1)).toHaveText(/QA again$/)
    await expect(row.getByRole("cell").nth(2)).toContainText(SMOKE_EDIT)
    await expect(preview.getByRole("columnheader", /^Your draft/).getByText("?")).toHaveAttribute(
      "title",
      "Your version is kept for these elements",
    )
  },
)
