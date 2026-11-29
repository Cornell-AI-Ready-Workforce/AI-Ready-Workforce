"use client"

import { Card } from "@/components/ui/card"
import { StatusBadge } from "@/components/ui/status-badge"
import {
  Table,
  TableBody,
  TableCaption,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"
import { describeReviewLifecycle, describeSessionStatus } from "@/lib/aiw/status-display"
import type { OperatorOrganizationRecentSession } from "@/lib/aiw/types"

// L541: a session with a stored score of any protocol other than steps_v1 shows this in place of its score time.
export const OLD_SCORE_HIDDEN = "Old score hidden"

// Split from operator-organization-detail.tsx, which is at its size baseline.
export function OperatorRecentSessions({
  sessions,
  formatTimestamp,
}: {
  sessions: OperatorOrganizationRecentSession[]
  formatTimestamp: (value: string | null) => string
}) {
  return (
    <Card size="sm" className="rounded-[12px] py-0">
      <Table>
        <TableCaption className="sr-only">Recent organization sessions.</TableCaption>
        <TableHeader>
          <TableRow>
            <TableHead scope="col">Session</TableHead>
            <TableHead scope="col">Status</TableHead>
            <TableHead scope="col">Review</TableHead>
            <TableHead scope="col">Created</TableHead>
            <TableHead scope="col">Last scored</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {sessions.length === 0 ? (
            <TableRow>
              <TableCell colSpan={5} className="py-8 text-center text-[var(--ops-text-subtle)]">
                No sessions yet.
              </TableCell>
            </TableRow>
          ) : (
            sessions.map((session) => (
              <TableRow key={session.id}>
                <TableHead scope="row" className="font-mono font-normal">
                  {session.id.slice(0, 8)}
                </TableHead>
                <TableCell>
                  <StatusBadge display={describeSessionStatus(session.status)} />
                </TableCell>
                <TableCell>
                  <StatusBadge display={describeReviewLifecycle(session.review_status)} />
                </TableCell>
                <TableCell className="tabular-nums text-[var(--ops-text-muted)]">
                  {formatTimestamp(session.created_at)}
                </TableCell>
                <TableCell className="tabular-nums text-[var(--ops-text-muted)]">
                  {session.score_status === "scoring_protocol_retired"
                    ? OLD_SCORE_HIDDEN
                    : formatTimestamp(session.last_scored_at)}
                </TableCell>
              </TableRow>
            ))
          )}
        </TableBody>
      </Table>
    </Card>
  )
}
