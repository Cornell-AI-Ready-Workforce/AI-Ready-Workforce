import type { ReactNode } from "react"

import { fourDSections } from "@/components/candidate/card-report"
import { FeedbackChatProvider, FeedbackChatWindow } from "@/components/candidate/feedback-chat"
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

// The page: one centred report frame of at most 1040 px. With the chat above
// 1160 px, the frame leaves a margin on each side for the corner window
// (`--chat-w`), its 20 px edge and a 16 px gap. From 1366 px down the frame
// stays 696 px wide, and the window covers only the frame's empty 32 px edge.
// Below 1272 px the frame gets narrower, so that the window still stops at the
// cards. The report keeps its place while the chat is open, minimized or ended
// (L787). At 1160 px and below the chat sits in the report, which leaves one
// column. The arm 3 page keeps the chat provider mounted while the chat is not
// available, so the report under it keeps its state when the chat starts or ends.
const CHAT_COLUMNS =
  "sm:max-[1161px]:px-8 min-[1161px]:max-w-none min-[1161px]:px-0 min-[1161px]:[--chat-w:clamp(300px,21.67vw,400px)] min-[1161px]:grid-cols-[max(min(696px,calc(100%_-_576px)),min(1040px,calc(100%_-_2_*_var(--chat-w)_-_72px)))] min-[1161px]:justify-center"

export function StepsReportLayout({ chat = null, children }: { chat?: StepsChat | null; children: ReactNode }) {
  const page = (
    <div className={`mx-auto grid w-full max-w-[824px] items-start px-4 py-12 ${chat ? CHAT_COLUMNS : "sm:max-w-[1104px] sm:px-8"}`}>
      <Card
        data-chat={chat ? "" : undefined}
        className="group/report min-w-0 gap-0 rounded-[var(--radius-card)] bg-canvas px-4 pt-8 pb-10 sm:px-10 min-[1161px]:data-chat:px-8"
      >
        {children}
      </Card>
      <FeedbackChatWindow placement="corner" />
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
