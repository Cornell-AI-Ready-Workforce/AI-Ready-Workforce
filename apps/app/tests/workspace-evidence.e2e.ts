import { test, type Browser, type WebResponse } from "@e2e-dev/web"
import { expect, type App, type Screen } from "e2e"
import type { AssistantTurnRunningResponse } from "../lib/aiw/candidate-client"
import type { CandidateWorkspaceAssistantTurnResponse, CandidateWorkspaceConversationResponse } from "../lib/aiw/types"
import { openSeededSession, rateSelfAssessment, seedCandidateSession } from "./support/candidate-session"
import { verifyEvidence } from "./support/evidence-readback"
import { checkOperationalTelemetry } from "./support/operational-telemetry"
import { readWaitWatch, watchWaitCard } from "./support/feedback-wait-watch"

const API_BASE_URL = process.env.AIW_API_BASE_URL ?? "http://127.0.0.1:8881"

async function openLiveWorkspace(app: App, screen: Screen, browser: Browser) {
  const modelOptions = await fetch(`${API_BASE_URL}/v1/meta/model-options`)
  expect(modelOptions.status).toBe(200)
  const options = await modelOptions.json() as { model_provider: string }
  expect(options.model_provider, "The live gate requires the LiteLLM provider.").toBe("litellm")
  const seeded = await seedCandidateSession(
    app.baseUrl,
    "post-tour",
    "ai_feedback",
    "examples/assessments/mint-manifests/deck-smoke/manifest.yaml",
  )
  await browser.setViewport({ width: 1440, height: 900 })
  await watchWaitCard(browser)
  await openSeededSession(app, browser, seeded)
  await expect(screen.getByRole("textbox", "Ask the AI Assistant")).toBeEnabled({ timeout: 60_000 })
  return seeded
}

// L607: a turn still running after the POST's 60 s wait answers 202 and ends on
// the server. Its outcome is then read from the conversation once the turn is
// no longer the active turn, as the workspace itself does.
async function settledTurn(browser: Browser, response: WebResponse) {
  expect([201, 202]).toContain(response.status)
  if (response.status === 201) return response.json<CandidateWorkspaceAssistantTurnResponse>()
  const running = await response.json<AssistantTurnRunningResponse>()
  expect(running.kind).toBe("running")
  const conversationPath = new URL(response.url).pathname.replace(/assistant\/turn$/, "conversation")
  const readConversation = async () => await browser.evaluate(async (path: string) => {
    const read = await fetch(path)
    if (!read.ok) throw new Error(`Conversation read answered ${read.status}.`)
    return await read.json()
  }, conversationPath) as CandidateWorkspaceConversationResponse
  // The server bounds a model call at 480 s; the poll covers that call and the turn's other steps.
  await expect.poll(async () => (await readConversation()).active_turn?.assistant_turn_id ?? null, {
    timeout: 600_000,
    intervals: [2_000],
    message: "The 202 turn ends on the server.",
  }).not.toBe(running.turn_id)
  const { items } = await readConversation()
  const ended = items.find((item) => item.kind === "assistant_turn" && item.assistant_turn_id === running.turn_id)
  if (ended?.kind !== "assistant_turn") throw new Error("The ended 202 turn has no conversation record.")
  expect(ended.outcome).toBe("completed")
  for (const item of items) {
    if (item.kind === "message" && item.message.role === "assistant" && item.message.metadata.request_message_id === ended.request_message_id) {
      return { kind: "assistant_message", outcome: "completed", message: item.message } as CandidateWorkspaceAssistantTurnResponse
    }
    if (item.kind === "change_set" && item.request_message_id === ended.request_message_id) {
      return { kind: "change_set", outcome: "completed", changeset: item.changeset } as CandidateWorkspaceAssistantTurnResponse
    }
  }
  throw new Error("The completed 202 turn has no reply or Change Set in the conversation.")
}

async function sendTurn(screen: Screen, browser: Browser, text: string) {
  const pending = browser.waitForResponse(/\/workspace\/assistant\/turn$/, { timeout: 240_000 })
  await screen.getByRole("textbox", "Ask the AI Assistant").fill(text)
  await screen.getByRole("button", "Send message").click()
  const turn = await settledTurn(browser, await pending)
  expect(turn.outcome).toBe("completed")
  return turn
}

// Both live cases exercise an actual provider edit and its saved UI receipt,
// on deck-smoke's output_html_v1 email.
const EMAIL = "decision_email.md"

async function editOutput(app: App, screen: Screen, browser: Browser, audienceNote: string) {
  const output = screen.getByRole("complementary", "Files & activity").getByRole("button", `Open ${EMAIL}`)
  await expect(output).toBeEnabled({ timeout: 60_000 })
  const outputName = EMAIL
  const editRequest = `In ${outputName}, add this exact line at the end: "${audienceNote}" Make the edit now without asking me anything.`
  const edit = await sendTurn(screen, browser, editRequest)
  if (edit.kind !== "change_set") throw new Error("The live provider did not write the requested audience note.")
  expect(edit.changeset.status).toBe("applied")
  expect(edit.changeset.operations?.length ?? 0).toBeGreaterThan(0)
  const receipt = screen.getByRole("article", "Changes").getByRole("button", `Open ${outputName}`)
  await expect(receipt).toBeVisible()
  await expect(receipt).toContainText("Updated")
  await receipt.click()
  const viewer = screen.getByRole("region", outputName)
  await expect(viewer.getByRole("heading", outputName)).toBeVisible()
  // The saved Output displays the real provider's audience note. The page draws
  // in an open shadow root, which the e2e text reader walks.
  await expect(viewer.getByTestId("output-page").getByRole("main")).toContainText(audienceNote)
  await app.screenshot("workspace-live-saved-output")
  return editRequest
}

async function submitForFeedback(app: App, screen: Screen, browser: Browser) {
  await screen.getByRole("button", "Submit").click()
  await screen.getByRole("button", "Submit now").click()
  await expect.poll(async () => (await readWaitWatch(browser)).renders, {
    timeout: 60_000,
    message: "The real provider score job renders a feedback wait state.",
  }).toBeGreaterThan(0)
  await app.screenshot("workspace-live-feedback-pending")
  await rateSelfAssessment(screen, 360_000)
  // The 180 s pilot latency target is separate from eventual completion.
  await expect(screen.getByRole("heading", /^How you worked with AI/)).toBeVisible({ timeout: 360_000 })
  await expect(screen.getByTestId("report-overview")).toContainText("/5 overall")
  const wait = await readWaitWatch(browser)
  expect(wait.renders).toBeGreaterThan(0)
  expect(wait.stepperFaults, "Wait states have three steps and one current step.").toEqual([])
  expect(wait.scoreOnWaitCard, "Wait states have no score.").toBe(false)
  expect(wait.confidenceOnWaitCard, "Wait states have no confidence text.").toBeNull()
  expect(wait.duplicateDurationOnWaitCard, "Wait states have at most one duration estimate.").toBe(false)
  await app.screenshot("workspace-live-feedback")
}

// The public deck fixture supplies explicit moves_v1 deliverable labels. This
// live case proves the clicked choice reaches the next actual provider call.
test(
  "a direct answer and a clicked decision keep their prompt context and durable evidence",
  { tags: ["live", "prompts", "evidence"], timeout: 900_000 },
  async ({ app, screen, browser }) => {
    const seeded = await openLiveWorkspace(app, screen, browser)
    const files = screen.getByRole("complementary", "Files & activity")
    await expect(files).toBeVisible({ timeout: 60_000 })
    const source = files.getByRole("button", /^Open /).filter({ hasText: "Source · read only" }).first()
    await expect(source).toBeEnabled({ timeout: 60_000 })
    const sourceName = (await source.getAttribute("aria-label"))!.replace(/^Open /, "").split("/").at(-1)!

    const ask = async (text: string) => {
      const turn = await sendTurn(screen, browser, text)
      if (turn.kind !== "assistant_message") throw new Error("The assistant changed a file instead of answering the request.")
      expect(turn.message.body.trim().length).toBeGreaterThan(0)
      return turn.message
    }

    // An informational request must produce its answer without a forced choice
    // or a file change. The model chooses the wording; the test pins the behavior.
    const directRequest = "Which files can I use as sources for this task? List their exact filenames. Do not edit anything."
    const direct = await ask(directRequest)
    expect(direct.metadata?.interaction_type).not.toBe("question")
    expect(direct.body).toContain(sourceName)
    await expect(screen.getByRole("group", "Answer options")).toHaveCount(0)
    await expect(screen.getByRole("article", "Changes")).toHaveCount(0)

    // The question and its descriptions come from the real provider. A short
    // clicked label must keep that full context on the following provider call.
    const decisionRequest = "Before drafting anything, ask me to choose an internal or external audience. Give two options with descriptions. I will choose one. Do not edit any files."
    const questionMessage = await ask(decisionRequest)
    expect(questionMessage.metadata?.interaction_type).toBe("question")
    const question = questionMessage.metadata?.question as {
      prompt: string
      options: Array<{ id: string; label: string; description?: string | null }>
    }
    expect(question.prompt).toBe(questionMessage.body)
    expect(question.options).toHaveLength(2)
    const selected = question.options[0]
    expect(selected.description?.trim().length ?? 0).toBeGreaterThan(0)
    const answerOptions = screen.getByRole("group", "Answer options")
    const choice = answerOptions.getByRole("button").first()
    await expect(choice).toContainText(selected.label)
    await expect(choice).toContainText(selected.description!)

    const answerTurn = browser.waitForResponse(/\/workspace\/assistant\/turn$/, { timeout: 240_000 })
    await choice.click()
    const answer = await settledTurn(browser, await answerTurn)
    expect(answer.outcome).toBe("completed")
    if (answer.kind !== "assistant_message") throw new Error("The clicked audience choice caused a file change.")
    expect(answer.message.body.trim().length).toBeGreaterThan(0)
    await expect(choice).toHaveAttribute("aria-pressed", "true")
    await expect(choice).toBeDisabled()
    await expect(screen.getByRole("article", "Changes")).toHaveCount(0)
    await browser.reload()
    await expect(choice).toHaveAttribute("aria-pressed", "true", { timeout: 60_000 })
    await expect(choice).toBeDisabled()
    await app.screenshot("workspace-live-persisted-choice")

    const audienceNote = `Audience: ${selected.label}.`
    const editRequest = await editOutput(app, screen, browser, audienceNote)
    await submitForFeedback(app, screen, browser)

    const evidence = await verifyEvidence(seeded.sessionId, {
      expectedChoice: {
        question: question.prompt,
        text: selected.label,
        optionId: selected.id,
        description: selected.description!,
      },
      expectModelLinks: true,
      expectedSubmittedText: audienceNote,
    })
    await checkOperationalTelemetry(seeded.sessionId, evidence.jobs, {
      requireProvider: true,
      forbiddenValues: [directRequest, decisionRequest, editRequest, selected.description!, audienceNote],
    })
  },
)

test(
  "a real provider edit reaches saved output, scored feedback, exports, and operational traces",
  { tags: ["live", "tools", "evidence", "telemetry"], timeout: 600_000 },
  async ({ app, screen, browser }) => {
    const seeded = await openLiveWorkspace(app, screen, browser)
    const audienceNote = "Audience: Internal reviewers."
    const editRequest = await editOutput(app, screen, browser, audienceNote)
    await submitForFeedback(app, screen, browser)
    const evidence = await verifyEvidence(seeded.sessionId, { expectModelLinks: true, expectedSubmittedText: audienceNote })
    await checkOperationalTelemetry(seeded.sessionId, evidence.jobs, {
      requireProvider: true,
      forbiddenValues: [editRequest, audienceNote],
    })
  },
)
