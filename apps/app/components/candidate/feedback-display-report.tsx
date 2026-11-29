"use client"

import { Component, type ReactNode, type RefObject } from "react"

import { CandidateApiClient, type FeedbackDisplayReport } from "@/lib/aiw/candidate-client"

// C7: tell the backend whether the served feedback instance reached the
// candidate. Fire-and-forget: the outcome never blocks or changes the page, a
// failed post is dropped silently (the endpoint is idempotent), and nothing is
// logged.
export function postFeedbackDisplayReport(
  sessionId: string,
  instanceId: string,
  report: FeedbackDisplayReport,
): void {
  new CandidateApiClient(sessionId).reportFeedbackDisplay(instanceId, report).catch(() => undefined)
}

export const FEEDBACK_RENDER_ERROR = "render_failed"
// Feedback was served for the session, but the report has no dimension card.
export const FEEDBACK_CONTENT_MISSING = "content_missing"

// Callback-ref body: runs when the rendered report commits (node attached), at
// most once per `sentRef`, and only when feedback was served.
export function reportFeedbackDisplayOnce(
  node: HTMLElement | null,
  sentRef: RefObject<boolean>,
  target: { sessionId: string; feedbackInstanceId: string | null; hasContent: boolean },
): void {
  if (!node || !target.feedbackInstanceId || sentRef.current) return
  sentRef.current = true
  postFeedbackDisplayReport(
    target.sessionId,
    target.feedbackInstanceId,
    target.hasContent ? { outcome: "displayed" } : { outcome: "failed", failure_code: FEEDBACK_CONTENT_MISSING },
  )
}

type BoundaryProps = {
  sessionId: string
  feedbackInstanceId: string | null
  children: ReactNode
}

type BoundaryState = { error: { value: unknown } | null; reported: boolean }

// Reports a feedback render crash as the failed outcome, then rethrows the same
// error so the route's existing error surface renders exactly as before.
// Two passes: componentDidCatch only runs once this boundary commits, so the
// first pass commits nothing and the second rethrows to the parent boundary.
export class FeedbackDisplayBoundary extends Component<BoundaryProps, BoundaryState> {
  state: BoundaryState = { error: null, reported: false }

  static getDerivedStateFromError(error: unknown): Partial<BoundaryState> {
    return { error: { value: error } }
  }

  componentDidCatch(): void {
    if (this.props.feedbackInstanceId) {
      postFeedbackDisplayReport(this.props.sessionId, this.props.feedbackInstanceId, {
        outcome: "failed",
        failure_code: FEEDBACK_RENDER_ERROR,
      })
    }
    this.setState({ reported: true })
  }

  render(): ReactNode {
    if (this.state.error && this.state.reported) throw this.state.error.value
    if (this.state.error) return null
    return this.props.children
  }
}
