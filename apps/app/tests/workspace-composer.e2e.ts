import { test } from "@e2e-dev/web"
import { expect } from "e2e"
import { openSeededSession, seedCandidateSession } from "./support/candidate-session"

// Needs `make qa-stack`; seed_qa_session.py publishes its family. Seeds a post-tour
// session and types without sending, so no model calls.
test("the composer puts the draft above a control row: + and mic left, Send right (L609)", { timeout: 120_000 }, async ({ app, screen, browser }) => {
  const seeded = await seedCandidateSession(app.baseUrl, "post-tour")
  await browser.setViewport({ width: 1440, height: 900 })
  await openSeededSession(app, browser, seeded)
  const composer = screen.getByRole("textbox", "Ask the AI Assistant")
  await expect(composer).toBeEnabled({ timeout: 60_000 })
  await composer.fill("One line for the composer check")
  await expect(screen.getByRole("button", "Send message")).toBeEnabled()

  const geometry = await browser.evaluate(() => {
    const field = document.querySelector<HTMLTextAreaElement>('textarea[aria-label="Ask the AI Assistant"]')!
    const attach = document.querySelector<HTMLButtonElement>('button[aria-label="Attach sources"]')!
    const mic = document.querySelector<HTMLButtonElement>('button[aria-label="Start dictation"]')!
    const send = document.querySelector<HTMLButtonElement>('button[aria-label="Send message"]')!
    // The composer box is the nearest ancestor that draws a border.
    let box: HTMLElement = field.parentElement!
    while (parseFloat(getComputedStyle(box).borderTopWidth) === 0) box = box.parentElement!
    const boxStyle = getComputedStyle(box)
    const boxRect = box.getBoundingClientRect()
    const innerLeft = boxRect.left + parseFloat(boxStyle.borderLeftWidth)
    const innerRight = boxRect.right - parseFloat(boxStyle.borderRightWidth)
    const innerBottom = boxRect.bottom - parseFloat(boxStyle.borderBottomWidth)
    const fieldRect = field.getBoundingClientRect()
    const [plus, dictate, submit] = [attach, mic, send].map((element) => element.getBoundingClientRect())
    const centre = (rect: DOMRect) => rect.top + rect.height / 2
    return {
      oneLine: field.scrollHeight <= field.clientHeight,
      radius: parseFloat(boxStyle.borderTopLeftRadius),
      composerRadius: parseFloat(boxStyle.getPropertyValue("--radius-composer")),
      boxWidth: boxRect.width,
      fieldAboveControls: Math.min(plus.top, dictate.top, submit.top) - fieldRect.bottom,
      fieldSpansBox: fieldRect.width / (innerRight - innerLeft),
      plusLeftInset: plus.left - innerLeft,
      micAfterPlus: dictate.left - plus.right,
      micInLeftHalf: dictate.right <= boxRect.left + boxRect.width / 2,
      sendAfterMic: submit.left - dictate.right,
      sendRightInset: innerRight - submit.right,
      rowCentreSpread: Math.max(centre(plus), centre(dictate), centre(submit)) - Math.min(centre(plus), centre(dictate), centre(submit)),
      controlsBottomInset: innerBottom - Math.max(plus.bottom, dictate.bottom, submit.bottom),
    }
  })
  expect(geometry.oneLine).toBe(true)
  // The radius is the candidate --radius-composer token (22 px).
  expect(geometry.composerRadius).toBe(22)
  expect(geometry.radius).toBeCloseTo(geometry.composerRadius, 0)
  // The box aligns with the 720 px thread text column.
  expect(geometry.boxWidth).toBeLessThanOrEqual(720.5)
  // Row 1: the draft, across the box, above every control.
  expect(geometry.fieldAboveControls).toBeGreaterThanOrEqual(0)
  expect(geometry.fieldSpansBox).toBeGreaterThan(0.9)
  // Row 2: + then the mic at the bottom left, Send at the bottom right, on one line.
  expect(geometry.plusLeftInset).toBeCloseTo(8, 0)
  expect(geometry.micAfterPlus).toBeGreaterThanOrEqual(0)
  expect(geometry.micInLeftHalf).toBe(true)
  expect(geometry.sendAfterMic).toBeGreaterThan(100)
  expect(geometry.sendRightInset).toBeCloseTo(8, 0)
  expect(geometry.rowCentreSpread).toBeLessThanOrEqual(1)
  expect(geometry.controlsBottomInset).toBeCloseTo(8, 0)
  await app.screenshot("workspace-composer-two-rows")
})
