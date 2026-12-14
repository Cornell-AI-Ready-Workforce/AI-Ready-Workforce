// @vitest-environment jsdom

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest"

import { assessmentSessionCookieNames } from "@/lib/aiw/assessment-session-cookies"

import { CandidateApiClient, CandidateApiError, isCandidateSessionPaused } from "@/lib/aiw/candidate-client"

describe("CandidateApiClient", () => {
  let client: CandidateApiClient

  beforeEach(() => {
    document.cookie = `${assessmentSessionCookieNames("session-1").csrf}=mock-csrf-token; path=/`
    document.cookie = `${assessmentSessionCookieNames("session-2").csrf}=second-csrf-token; path=/`
    client = new CandidateApiClient("session-1")
    vi.stubGlobal("fetch", vi.fn())
  })

  afterEach(() => {
    for (const id of ["session-1", "session-2"]) {
      document.cookie = `${assessmentSessionCookieNames(id).csrf}=; Max-Age=0; path=/`
    }
    vi.restoreAllMocks()
  })

  function mockFetchResponse(body: unknown, status = 200) {
    vi.mocked(fetch).mockResolvedValueOnce(
      new Response(JSON.stringify(body), {
        status,
        headers: { "Content-Type": "application/json" },
      }),
    )
  }

  function lastFetchCall() {
    const calls = vi.mocked(fetch).mock.calls
    return {
      url: calls.at(-1)?.[0] as string,
      init: calls.at(-1)?.[1] as RequestInit,
    }
  }

  it("passes read cancellation to fetch", async () => {
    const controller = new AbortController()
    vi.mocked(fetch).mockImplementationOnce((_url, init) => new Promise((_resolve, reject) => {
      init?.signal?.addEventListener("abort", () => reject(init.signal?.reason))
    }))
    const read = client.listWorkspaceArtifacts(controller.signal)
    controller.abort()
    await expect(read).rejects.toMatchObject({ name: "AbortError" })
  })

  it("sends the action's traceparent only on the request it is given to", async () => {
    const traceParent = "00-0af7651916cd43dd8448eb211c80319c-b7ad6b7169203331-00"
    mockFetchResponse({ artifact: { artifact_id: "artifact-1" } }, 201)
    await client.saveWorkspaceArtifactRevision(
      "artifact-1",
      { base_revision_id: "rev-1", base_content_hash: "sha256:1", content: "Draft", client_save_id: "save-1" },
      traceParent,
    )
    expect(lastFetchCall().init.headers).toMatchObject({ traceparent: traceParent, "X-CSRF-Token": "mock-csrf-token" })

    mockFetchResponse({ items: [] })
    await client.listWorkspaceArtifactRevisions("artifact-1")
    expect(lastFetchCall().init.headers).not.toHaveProperty("traceparent")
  })

  it("loads canonical Workspace artifacts through the candidate proxy", async () => {
    mockFetchResponse({ items: [] })

    await client.listWorkspaceArtifacts()

    expect(lastFetchCall().url).toBe("/api/candidate/session-1/workspace/artifacts")
    expect(lastFetchCall().init.method).toBe("GET")
  })

  it("loads one canonical Workspace artifact by encoded id", async () => {
    mockFetchResponse({ artifact_id: "artifact/1" })

    await client.getWorkspaceArtifact("artifact/1")

    expect(lastFetchCall().url).toBe(
      "/api/candidate/session-1/workspace/artifacts/artifact%2F1",
    )
  })

  it("loads canonical conversation and message feeds", async () => {
    mockFetchResponse({ items: [] })
    await client.getWorkspaceConversation()
    expect(lastFetchCall().url).toBe("/api/candidate/session-1/workspace/conversation")

    mockFetchResponse({ items: [] })
    await client.listWorkspaceMessages()
    expect(lastFetchCall().url).toBe("/api/candidate/session-1/workspace/messages")
  })

  it("lists, creates, and removes durable Workspace context", async () => {
    mockFetchResponse({ items: [] })
    await client.listWorkspaceContext()
    expect(lastFetchCall().url).toBe("/api/candidate/session-1/workspace/context")

    const input = {
      context_item_id: "11111111-1111-4111-8111-111111111111",
      source_kind: "assistant_message" as const,
      source_id: "message-1",
      source_revision_id: null,
      source_content_hash: "1".repeat(64),
      segments: [{
        text_node_id: "message-body",
        start_utf16: 0,
        end_utf16: 4,
        quote_sha256: "2".repeat(64),
      }],
    }
    mockFetchResponse(input)
    await client.addWorkspaceContext(input)
    expect(lastFetchCall().url).toBe("/api/candidate/session-1/workspace/context")
    expect(lastFetchCall().init.method).toBe("POST")
    expect(JSON.parse(lastFetchCall().init.body as string)).toEqual(input)

    mockFetchResponse(input)
    await client.removeWorkspaceContext("context/1")
    expect(lastFetchCall().url).toBe(
      "/api/candidate/session-1/workspace/context/context%2F1",
    )
    expect(lastFetchCall().init.method).toBe("DELETE")
  })

  it("uploads transient Workspace dictation without forcing a JSON content type", async () => {
    mockFetchResponse({ transcript: "Draft from speech" }, 201)
    const audio = new Blob(["audio"], { type: "audio/webm" })

    await client.transcribeWorkspaceDictation(audio, 1250)

    const { url, init } = lastFetchCall()
    expect(url).toBe("/api/candidate/session-1/workspace/dictation/transcribe")
    expect(init.method).toBe("POST")
    expect(init.headers).toMatchObject({ "X-CSRF-Token": "mock-csrf-token" })
    expect(init.headers).not.toHaveProperty("Content-Type")
    expect(init.body).toBeInstanceOf(FormData)
    const body = init.body as FormData
    expect(body.get("duration_ms")).toBe("1250")
    expect(body.get("file")).toBeInstanceOf(File)
  })

  it("persists a Workspace message with CSRF protection", async () => {
    mockFetchResponse({ message_id: "message-1" })

    await client.postWorkspaceMessage("Revise the memo")

    const { url, init } = lastFetchCall()
    expect(url).toBe("/api/candidate/session-1/workspace/messages")
    expect(init.method).toBe("POST")
    expect(init.headers).toMatchObject({ "X-CSRF-Token": "mock-csrf-token" })
    expect(JSON.parse(init.body as string)).toEqual({ body: "Revise the memo" })
  })

  it("reads each session's CSRF cookie afresh for mutations", async () => {
    mockFetchResponse({ message_id: "message-2" })
    await new CandidateApiClient("session-2").postWorkspaceMessage("Revise the memo")
    expect(lastFetchCall().init.headers).toMatchObject({ "X-CSRF-Token": "second-csrf-token" })
    document.cookie = `${assessmentSessionCookieNames("session-1").csrf}=refreshed-csrf-token; path=/`
    mockFetchResponse({ message_id: "message-3" })
    await client.postWorkspaceMessage("Revise the memo")
    expect(lastFetchCall().init.headers).toMatchObject({ "X-CSRF-Token": "refreshed-csrf-token" })
  })

  it("persists typed Workspace question-answer metadata", async () => {
    mockFetchResponse({ message_id: "message-2" })

    await client.postWorkspaceMessage("Keep it concise", {
      interaction_type: "question_answer",
      question_message_id: "question-1",
      selected_option_id: "concise",
      free_text: null,
    })

    expect(JSON.parse(lastFetchCall().init.body as string)).toEqual({
      body: "Keep it concise",
      metadata: {
        interaction_type: "question_answer",
        question_message_id: "question-1",
        selected_option_id: "concise",
        free_text: null,
      },
    })
  })

  it("posts the attached source ids with a message (L346)", async () => {
    mockFetchResponse({ message_id: "message-2" })

    await client.postWorkspaceMessage("Read these", undefined, undefined, ["artifact-1", "artifact-2"])

    expect(JSON.parse(lastFetchCall().init.body as string)).toEqual({
      body: "Read these",
      attached_artifact_ids: ["artifact-1", "artifact-2"],
    })
  })

  it("dispatches and retries assistant turns from persisted messages", async () => {
    mockFetchResponse({ kind: "assistant_message", message: {} })
    await client.assistantTurn("message-1")
    expect(lastFetchCall().url).toBe("/api/candidate/session-1/workspace/assistant/turn")
    // A turn can outlast the read deadline, so it carries no abort signal.
    expect(lastFetchCall().init.signal).toBeUndefined()
    expect(JSON.parse(lastFetchCall().init.body as string)).toEqual({
      request_message_id: "message-1",
    })

    mockFetchResponse({ kind: "assistant_message", message: {} })
    await client.assistantTurn("message-1", "turn-failed")
    expect(JSON.parse(lastFetchCall().init.body as string)).toEqual({
      request_message_id: "message-1",
      retry_of_assistant_turn_id: "turn-failed",
    })
  })

  it("returns a 202 running answer as the turn's body (L607)", async () => {
    mockFetchResponse({ kind: "running", turn_id: "turn-1" }, 202)
    await expect(client.assistantTurn("message-1")).resolves.toEqual({ kind: "running", turn_id: "turn-1" })
  })

  it("names the retried turn when cancelling a retry", async () => {
    mockFetchResponse({ turn_id: "turn-retry", status: "cancelled" })
    await client.cancelAssistantTurn("message-1")
    expect(lastFetchCall().url).toBe(
      "/api/candidate/session-1/workspace/assistant/turn/cancel",
    )
    expect(JSON.parse(lastFetchCall().init.body as string)).toEqual({
      request_message_id: "message-1",
    })

    mockFetchResponse({ turn_id: "turn-retry", status: "cancelled" })
    await client.cancelAssistantTurn("message-1", "turn-failed")
    expect(JSON.parse(lastFetchCall().init.body as string)).toEqual({
      request_message_id: "message-1",
      retry_of_assistant_turn_id: "turn-failed",
    })
  })

  it("loads progress and persists deliverable selection", async () => {
    mockFetchResponse({ deliverables: [] })
    await client.getWorkspaceProgress()
    expect(lastFetchCall().url).toBe("/api/candidate/session-1/workspace/progress")

    mockFetchResponse({ key: "proposal_summary" })
    await client.selectWorkspaceDeliverable("proposal/summary", "artifact-1")
    expect(lastFetchCall().url).toBe(
      "/api/candidate/session-1/workspace/deliverables/proposal%2Fsummary/selection",
    )
    expect(JSON.parse(lastFetchCall().init.body as string)).toEqual({
      artifact_id: "artifact-1",
    })
  })

  it("restores a revision on its base and marks an assistant-update read", async () => {
    mockFetchResponse({ artifact: { artifact_id: "artifact/1" } }, 201)
    await client.restoreWorkspaceArtifactRevision("artifact/1", "revision/1", {
      base_revision_id: "revision-3",
      base_content_hash: "sha256:3",
      client_save_id: "save-1",
    })
    expect(lastFetchCall().url).toBe(
      "/api/candidate/session-1/workspace/artifacts/artifact%2F1/revisions/revision%2F1/restore",
    )
    expect(lastFetchCall().init.method).toBe("POST")
    expect(JSON.parse(lastFetchCall().init.body as string)).toEqual({
      base_revision_id: "revision-3",
      base_content_hash: "sha256:3",
      client_save_id: "save-1",
    })

    mockFetchResponse({ artifact_id: "artifact/1" })
    await client.getWorkspaceArtifact("artifact/1", { openTrigger: "assistant_update" })
    expect(lastFetchCall().url).toBe(
      "/api/candidate/session-1/workspace/artifacts/artifact%2F1?open_trigger=assistant_update",
    )
  })

  it("records a view mode and its revision through the candidate proxy, accepting an empty 204", async () => {
    vi.mocked(fetch).mockResolvedValueOnce(new Response(null, { status: 204 }))

    await expect(
      client.recordWorkspaceArtifactView("artifact/1", { view_mode: "source", revision_id: "revision-3" }),
    ).resolves.toBeUndefined()

    expect(lastFetchCall().url).toBe("/api/candidate/session-1/workspace/artifacts/artifact%2F1/views")
    expect(lastFetchCall().init.method).toBe("POST")
    expect(lastFetchCall().init.headers).toMatchObject({ "X-CSRF-Token": "mock-csrf-token" })
    expect(JSON.parse(lastFetchCall().init.body as string)).toEqual({
      view_mode: "source",
      revision_id: "revision-3",
    })
  })

  it("keeps event ingest idempotent", async () => {
    mockFetchResponse({ accepted: 1 })

    await client.ingestEvents([{ event_type: "test", payload: {} }])

    const headers = lastFetchCall().init.headers as Record<string, string>
    expect(headers["Idempotency-Key"]).toBeDefined()
  })

  it("reports a feedback display outcome and accepts the empty 204 reply", async () => {
    vi.mocked(fetch).mockResolvedValueOnce(new Response(null, { status: 204 }))

    await expect(
      client.reportFeedbackDisplay("instance/1", { outcome: "failed", failure_code: "render_failed" }),
    ).resolves.toBeUndefined()

    expect(lastFetchCall().url).toBe("/api/candidate/session-1/feedback-instance/instance%2F1/displayed")
    expect(lastFetchCall().init.method).toBe("POST")
    expect(JSON.parse(lastFetchCall().init.body as string)).toEqual({
      outcome: "failed",
      failure_code: "render_failed",
    })
    expect((lastFetchCall().init.headers as Record<string, string>)["X-CSRF-Token"]).toBe("mock-csrf-token")
  })

  it("pauses and resumes the timer with CSRF protection and an empty body (L743)", async () => {
    const paused = { timebox_state: "paused", timebox_deadline_at: null, timebox_remaining_seconds: 2472, time_remaining_minutes: 42 }
    mockFetchResponse(paused)
    await expect(client.pauseTimebox()).resolves.toEqual(paused)
    expect(lastFetchCall().url).toBe("/api/candidate/session-1/timebox/pause")
    expect(lastFetchCall().init).toMatchObject({ method: "POST", body: undefined, headers: { "X-CSRF-Token": "mock-csrf-token" } })

    const running = { ...paused, timebox_state: "running", timebox_deadline_at: "2026-12-13T15:41:12Z" }
    mockFetchResponse(running)
    await expect(client.resumeTimebox()).resolves.toEqual(running)
    expect(lastFetchCall().url).toBe("/api/candidate/session-1/timebox/resume")
    expect(lastFetchCall().init).toMatchObject({ method: "POST", body: undefined })
  })

  it("names a write refused because the timer is paused", () => {
    expect(isCandidateSessionPaused(new CandidateApiError("paused", 409, "candidate_session_paused"))).toBe(true)
    expect(isCandidateSessionPaused(new CandidateApiError("busy", 409, "assistant_turn_in_progress"))).toBe(false)
    expect(isCandidateSessionPaused(new CandidateApiError("paused", 403, "candidate_session_paused"))).toBe(false)
    expect(isCandidateSessionPaused(new Error("candidate_session_paused"))).toBe(false)
  })

  it("surfaces explicit candidate API failures", async () => {
    mockFetchResponse({ detail: "Session expired", error_code: "session_expired" }, 401)

    await expect(client.getWorkspaceProgress()).rejects.toEqual(
      new CandidateApiError("Session expired", 401, "session_expired"),
    )
  })
})
