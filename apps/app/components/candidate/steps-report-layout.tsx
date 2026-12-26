import type { ReactNode } from "react"

import { fourDSections } from "@/components/candidate/card-report"
import { FeedbackChatDrawer, FeedbackChatProvider } from "@/components/candidate/feedback-chat"
import { Card } from "@/components/ui/card"
import type { FluencyDimensionSection } from "@/lib/aiw/types"

// Arm 3 on Task 1 or on a one-task session. `available` is false before the
// backend opens the chat, after Task 2 launches, and after a one-task Submit.
export interface StepsChat {
  sessionId: string
  sections: FluencyDimensionSection[]
  available: boolean
  oneTask: boolean
}

// The page: a report frame of at most 1040 px, or 760 px with the chat. With
// the chat (owner pick 3A: open from the report's load) the drawer takes a
// second 300–370 px column above 1040 px; at 1040 px and below, and without the
// chat, there is one column.
// Pilot feedback item 07 (Option A): the report stays centred, and the drawer
// docks 32 px from the right edge. The report moves left only as far as it
// must to clear the drawer and its 22 px gap (760 + 22 + 370 + 32 = 1184 px),
// and below 1216 px the pair fills the width as one block. The chat sets each
// side's padding: Tailwind emits `sm:` rules after the `min-[1041px]:` rules,
// so a symmetric `sm:px-8` would override the computed left padding and pin
// the report 32 px from the left edge. The arm 3 page keeps the chat provider
// mounted while the chat is not available, so the report under it keeps its
// state when the chat starts or ends.
export function StepsReportLayout({ chat = null, children }: { chat?: StepsChat | null; children: ReactNode }) {
  const columns = chat?.available
    ? "sm:pr-8 sm:max-[1041px]:pl-8 min-[1041px]:max-w-none min-[1041px]:grid-cols-[minmax(0,760px)_minmax(300px,370px)] min-[1041px]:justify-between min-[1041px]:pl-[max(32px,min(calc((100%_-_760px)_/_2),calc(100%_-_1184px)))]"
    : "sm:max-w-[1104px] sm:px-8"
  const page = (
    <div className={`mx-auto grid w-full max-w-[824px] items-start gap-[22px] px-4 py-12 ${columns}`}>
      <Card className="min-w-0 gap-0 rounded-[var(--radius-card)] bg-canvas px-4 pt-8 pb-10 sm:px-10">{children}</Card>
      <FeedbackChatDrawer placement="column" />
    </div>
  )
  if (!chat) return page
  return (
    <FeedbackChatProvider
      source={chat.available ? { sessionId: chat.sessionId, dimensions: fourDSections(chat.sections), oneTask: chat.oneTask } : null}
    >
      {page}
    </FeedbackChatProvider>
  )
}
