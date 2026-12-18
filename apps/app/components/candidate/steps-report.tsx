import type { ReactNode, Ref } from "react"
import { ArrowRightIcon, CheckIcon } from "lucide-react"

import { fourDSections, hasOverallScore } from "@/components/candidate/card-report"
import { FeedbackChatDrawer, FeedbackChatProvider, FeedbackChatTalkRow } from "@/components/candidate/feedback-chat"
import { Badge } from "@/components/ui/badge"
import { Card, CardContent } from "@/components/ui/card"
import { DefinitionGloss } from "@/components/ui/definition-gloss"
import { ImprovementBonusReminder } from "@/components/candidate/self-reflection-form"
import { StepsAfLines } from "@/components/candidate/steps-af-lines"
import { sanitizeQuotingText } from "@/lib/aiw/candidate-feedback-sanitize"
import type {
  AdaptiveFlexibilityV3,
  AssessmentDebrief,
  BonusReminderVariant,
  FeedbackLine,
  FluencyDimensionSection,
  SelfReflectionDimension,
  SelfReflectionStatus,
} from "@/lib/aiw/types"

// The steps_v1 (AI Fluency Scorer) report parts, in the LIVE card frame of the
// WS22 owner mock (feedback-chat-design.html, sections `mock` and `uptake`;
// L502). Sizes are the nearest design tokens to the mock.

const REPORT_HEADING = "How you worked with AI"
const REFLECT_HEADING = "Reflect on Task 1"
const TOP_TIP_LABEL = "Top tip to try"
const DID_WELL_LABEL = "What you did well"
const DID_WELL_EMPTY = "Not observed in this task"
const WAYS_TO_IMPROVE_LABEL = "Ways to improve"
const ADAPTIVE_FLEXIBILITY_LABEL = "Adaptive Flexibility"
const CARDS_FAILED_ERROR = "Your written feedback couldn’t be prepared."
const ADAPTIVE_FLEXIBILITY_KEY = "adaptive_flexibility"

const labelClass = "text-[11px] font-medium uppercase tracking-[0.12em] text-[var(--color-body)]"
const lineClass = "text-[14px] leading-[1.5] text-[var(--color-label)]"
const detailClass = "text-[14px] leading-[1.5] text-[var(--color-body)]"
const chipClass = "h-auto border-[var(--color-border-default)] py-1 tabular-nums"
// A pill on the default inputs (DESIGN.md §4); rounded-full, px-3 and py-1 are
// the fallback where the browser has no lh, cap or :has().
const navLinkClass =
  "pill rounded-full border border-[var(--color-border-default)] bg-[var(--color-surface-card)] px-3 py-1 text-[11px] text-[var(--color-label)] hover:border-[var(--color-accent)] hover:text-[var(--color-accent)]"

type CardsState = "ready" | "failed"

// The card writer failed: the cards keep their levels and show no lines.
function cardsState(debrief: AssessmentDebrief): CardsState {
  return debrief.card_check?.status === "failed" ? "failed" : "ready"
}

// Arm 3 on Task 1 or on a one-task session. `available` is false before the
// backend opens the chat, after Task 2 launches, and after a one-task Submit.
export interface StepsChat {
  sessionId: string
  sections: FluencyDimensionSection[]
  available: boolean
  oneTask: boolean
}

// The mock's page: a 760 px report frame. With the chat (owner pick 3A: open
// from the report's load) the drawer takes a second 300–370 px column above
// 1040 px; at 1040 px and below, and without the chat, there is one column.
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
    : "sm:px-8 min-[1041px]:grid-cols-[minmax(0,760px)]"
  const page = (
    <div className={`mx-auto grid w-full max-w-[824px] items-start gap-[22px] px-4 py-12 ${columns}`}>
      <Card className="min-w-0 gap-0 rounded-[var(--radius-card)] bg-canvas px-4 pt-[22px] pb-8 sm:px-8">{children}</Card>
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

// A null task is a one-task session: the header names no task (L568).
function StepsPageHeader({ task, heading, lead = null }: { task: number | null; heading: string; lead?: string | null }) {
  return (
    <header className="flex flex-col gap-3">
      <p className="text-[11px] uppercase tracking-[0.14em] text-[var(--color-body)]">
        AI FLUENCY ASSESSMENT{task === null ? null : ` · TASK ${task}`}
      </p>
      <h1 className="text-[25px] font-[var(--aiw-heading-weight)] leading-[1.15] tracking-[-0.01em] text-[var(--color-heading)]">
        {heading}
      </h1>
      {lead ? <p className="max-w-[62ch] text-[15px] leading-[1.5] text-[var(--color-body)]">{lead}</p> : null}
    </header>
  )
}

// The score box is identical across the three arms: the shown overall, the four
// dimensions it averages, and the bonus reminder when the run pays one.
function StepsScoreBox({
  overall,
  error = null,
  errorRef,
  dimensionLabels,
  reminder,
}: {
  overall: number | null
  error?: string | null
  /** L282: a Begin Task 2 press focuses the error when the score gate is the first gap. */
  errorRef?: Ref<HTMLParagraphElement>
  dimensionLabels: string[]
  reminder: BonusReminderVariant | null
}) {
  return (
    <Card size="report">
      <CardContent className="flex flex-col gap-1 px-4 py-4">
        {error ? (
          <p ref={errorRef} tabIndex={-1} role="alert" className="text-[14px] leading-[1.5] text-ruby">{error}</p>
        ) : overall === null ? (
          <p className="text-[14px] font-medium text-[var(--color-muted)]">Not yet observed</p>
        ) : (
          <>
            <p className="flex flex-wrap items-baseline gap-1.5">
              <span className="text-[36px] font-[var(--aiw-heading-weight)] leading-none tabular-nums text-[var(--color-accent)]">
                {overall}
              </span>
              <span className="text-[14px] text-[var(--color-body)]">/5 overall</span>
            </p>
            <p className="text-[11px] leading-[1.5] text-[var(--color-muted)]">{dimensionLabels.join(" · ")}</p>
          </>
        )}
      </CardContent>
      {reminder ? (
        <p className="border-t border-border-default bg-[var(--color-accent-tint)] px-4 py-3 text-[14px] leading-[1.5] text-[var(--color-label)]">
          <ImprovementBonusReminder variant={reminder} />
        </p>
      ) : null}
    </Card>
  )
}

// The Task 1 top tip on Pine tint. Task 2 has no top tip, so no box.
function StepsSummary({ debrief, state }: { debrief: AssessmentDebrief; state: CardsState }) {
  if (state === "failed") {
    return (
      <Card size="report" className="bg-[var(--color-ruby-bg)] ring-[var(--color-ruby-bd)]">
        <CardContent className="px-4 py-4">
          <p role="alert" className="text-[14px] leading-[1.5] text-[var(--color-heading)]">
            {CARDS_FAILED_ERROR}
          </p>
        </CardContent>
      </Card>
    )
  }
  const tip = sanitizeQuotingText(debrief.top_tip?.line)
  if (tip === null) return null
  return (
    <Card size="report">
      <CardContent className="flex flex-col gap-1.5 bg-[var(--color-accent-tint)] px-4 py-3">
        <p className={labelClass}>{TOP_TIP_LABEL}</p>
        <p className={lineClass}>{tip}</p>
      </CardContent>
    </Card>
  )
}

// Header and overview of the feedback report (arms 2 and 3, and Task 2).
export function StepsReportTop({
  debrief,
  task,
  overviewId,
  showBonusReminder,
}: {
  debrief: AssessmentDebrief
  task: number | null
  overviewId: string
  showBonusReminder: boolean
}) {
  return (
    <>
      <StepsPageHeader task={task} heading={REPORT_HEADING} />
      <div id={overviewId} data-testid="report-overview" className="flex scroll-mt-4 flex-col gap-4">
        {hasOverallScore(debrief.fluency_sections) ? (
          <StepsScoreBox
            overall={debrief.overall_score_out_of_5 ?? null}
            dimensionLabels={fourDSections(debrief.fluency_sections).map((section) => section.label)}
            reminder={showBonusReminder ? (debrief.bonus_reminder_variant ?? "improve") : null}
          />
        ) : null}
        <StepsSummary debrief={debrief} state={cardsState(debrief)} />
      </div>
    </>
  )
}

// Arm 1 Task 1: the header with the reflection lead, the same score box, and
// the dimensions as plain rows (the mock has no definition controls here).
export function StepsReflectionIntro({
  status,
  lead,
  definitionsLead,
  scoreErrorRef,
}: {
  status: SelfReflectionStatus
  lead: string
  definitionsLead: string
  scoreErrorRef: Ref<HTMLParagraphElement>
}) {
  return (
    <>
      <StepsPageHeader task={1} heading={REFLECT_HEADING} lead={lead} />
      <StepsScoreBox
        overall={status.overall_score_out_of_5}
        error={status.score_state === "failed" ? status.score_error_detail : null}
        errorRef={scoreErrorRef}
        dimensionLabels={status.dimensions.map((dimension) => dimension.label)}
        reminder={status.improvement_bonus ? (status.bonus_reminder_variant ?? "improve") : null}
      />
      <StepsDefinitionsCard lead={definitionsLead} dimensions={status.dimensions} />
    </>
  )
}

function StepsDefinitionsCard({ lead, dimensions }: { lead: string; dimensions: SelfReflectionDimension[] }) {
  return (
    <Card size="report">
      <CardContent className="flex flex-col gap-2 px-4 py-4">
        <p className={lineClass}>{lead}</p>
        <dl className="flex flex-col gap-2">
          {dimensions.map((dimension) => (
            <div
              key={dimension.key}
              className="flex flex-wrap items-baseline gap-x-3 gap-y-1 border-t border-[var(--color-border-default)] pt-2"
            >
              <dt className="min-w-24 text-[14px] font-medium text-[var(--color-heading)]">{dimension.label}</dt>
              <dd className={detailClass}>{dimension.subtitle}</dd>
            </div>
          ))}
        </dl>
      </CardContent>
    </Card>
  )
}

// A quote is the person's exact words, code-checked against their messages and
// edits (spec §5), so it is shown verbatim rather than through the coaching
// sanitizer. Model-written text (line, why, message) is rendered after bidi
// controls are removed; no word list withholds it (L176). The example message
// stands alone in quotes (L67); an action tip has none (L113). The text wraps
// with overflow-wrap: anywhere, as the chat does: a long link in a quote or a
// message breaks inside itself and stays inside the card.
function FeedbackLineItem({
  item,
  kind,
  markTopTip,
}: {
  item: FeedbackLine
  kind: "did_well" | "improve"
  markTopTip: boolean
}) {
  const line = sanitizeQuotingText(item.line)
  if (line === null) return null
  const quote = item.quote?.trim() || null
  const why = sanitizeQuotingText(item.why)
  const tryMessage = kind === "improve" ? sanitizeQuotingText(item.try_message) : null
  const Marker = kind === "did_well" ? CheckIcon : ArrowRightIcon
  return (
    <li className="grid grid-cols-[16px_minmax(0,1fr)] items-start gap-1.5">
      <Marker
        aria-hidden="true"
        className={`mt-[3px] size-4 ${kind === "did_well" ? "text-[var(--color-accent)]" : "text-[var(--color-heading)]"}`}
      />
      <div className="flex min-w-0 flex-col gap-1 wrap-anywhere">
        <p className={lineClass}>
          {markTopTip ? (
            <Badge
              variant="accent"
              className="mr-1.5 h-auto rounded-[4px] border-transparent bg-[var(--color-accent-soft)] px-1.5 py-0 align-[1px] text-[11px] font-semibold uppercase tracking-[0.06em]"
            >
              {TOP_TIP_LABEL}
            </Badge>
          ) : null}
          {line}
        </p>
        {quote ? <p className={detailClass}>“{quote}”</p> : null}
        {why ? <p className={detailClass}>{why}</p> : null}
        {tryMessage ? (
          <p className="rounded-[var(--radius-control)] bg-[var(--color-surface-subtle)] px-2 py-1.5 text-[14px] leading-[1.5] text-[var(--color-label)]">
            “{tryMessage}”
          </p>
        ) : null}
      </div>
    </li>
  )
}

function CardHeading({ label, definition, subtitle }: { label: string; definition: string | null; subtitle: string | null }) {
  return (
    <div className="flex min-w-0 flex-col gap-0.5">
      <div className="flex items-center gap-1.5">
        <h2 className="min-w-0 text-[18px] font-normal leading-[1.3] text-[var(--color-heading)]">{label}</h2>
        {definition ? <DefinitionGloss label={label} definition={definition} /> : null}
      </div>
      {subtitle ? <p className={detailClass}>{subtitle}</p> : null}
    </div>
  )
}

function LineColumn({
  label,
  items,
  kind,
  topTipIndex,
}: {
  label: string
  items: FeedbackLine[]
  kind: "did_well" | "improve"
  topTipIndex: number | null
}) {
  return (
    <div className="flex flex-col gap-1.5">
      <h3 className={labelClass}>{label}</h3>
      {/* Only "What you did well" renders with no items; "Ways to improve" is left out instead. */}
      {items.length > 0 ? (
        <ul className="flex flex-col gap-3">
          {items.map((item, index) => (
            <FeedbackLineItem key={item.line_id ?? String(index)} item={item} kind={kind} markTopTip={index === topTipIndex} />
          ))}
        </ul>
      ) : (
        <p className={detailClass}>{DID_WELL_EMPTY}</p>
      )}
    </div>
  )
}

// One dimension card: title with the gloss, subtitle, the level as an "N/5"
// chip (L502), then "What you did well" and "Ways to improve", and, while the
// arm 3 chat takes messages, the talk row. With the lines ready, "What you did
// well" always shows, with one plain "Not observed in this task" line when it
// has no items (L313); "Ways to improve" shows only with items. When the card
// check failed the lines are left out (the summary box carries the error). The
// levels stand in every case.
function StepsDimensionCard({
  section,
  anchorId,
  lines,
  topTipLineIndex,
}: {
  section: FluencyDimensionSection
  anchorId: string
  lines: CardsState
  /** Index into `section.improve` of the one line marked as the top tip. */
  topTipLineIndex: number | null
}) {
  const { did_well: didWell, improve, score_out_of_5: level } = section
  const chip = level == null ? null : `${level}/5`
  return (
    <Card size="report" id={anchorId} className="scroll-mt-4">
      <CardContent className="flex flex-col gap-3 px-4 py-4">
        <div className="flex items-start justify-between gap-3">
          <CardHeading label={section.label} definition={section.definition} subtitle={section.subtitle} />
          {chip === null ? null : (
            <Badge data-testid="dimension-chip" variant="neutral" className={chipClass}>
              {chip}
            </Badge>
          )}
        </div>
        {lines === "ready" ? (
          <div className={`grid gap-4 ${improve.length > 0 ? "sm:grid-cols-2" : ""}`}>
            <LineColumn label={DID_WELL_LABEL} items={didWell} kind="did_well" topTipIndex={null} />
            {improve.length > 0 ? (
              <LineColumn label={WAYS_TO_IMPROVE_LABEL} items={improve} kind="improve" topTipIndex={topTipLineIndex} />
            ) : null}
          </div>
        ) : null}
        <FeedbackChatTalkRow dimensionLabel={section.label} />
      </CardContent>
    </Card>
  )
}

// Task 2 only, all arms: the dimension cards' heading (title with the gloss,
// subtitle), then the change line (`af_line`) and the steps lines (L505, L533).
// The card has no chip and shows no score and no confidence.
function StepsAdaptiveFlexibilityCard({
  anchorId,
  debrief,
  adaptive,
}: {
  anchorId: string
  debrief: AssessmentDebrief
  adaptive: AdaptiveFlexibilityV3
}) {
  return (
    <Card size="report" id={anchorId} className="scroll-mt-4">
      <CardContent className="flex flex-col gap-3 px-4 py-4">
        <CardHeading label={ADAPTIVE_FLEXIBILITY_LABEL} definition={adaptive.definition} subtitle={adaptive.subtitle} />
        {adaptive.af_line ? <p className={lineClass}>{adaptive.af_line}</p> : null}
        <StepsAfLines debrief={debrief} />
      </CardContent>
    </Card>
  )
}

interface TopTipPosition {
  sectionKey: string
  lineIndex: number
}

// "The top tip is marked once": the first improve line the backend flagged,
// in page order.
function findTopTip(sections: FluencyDimensionSection[]): TopTipPosition | null {
  for (const section of sections) {
    const lineIndex = section.improve.findIndex((line) => line.is_top_tip)
    if (lineIndex >= 0) return { sectionKey: section.key, lineIndex }
  }
  return null
}

// Section links, the card groups, the Task 2 Adaptive Flexibility card, and,
// at 1040 px and below, the arm 3 chat drawer.
export function StepsReportSections({
  debrief,
  groups,
  anchors,
}: {
  debrief: AssessmentDebrief
  /** Group label and its cards, in page order. */
  groups: [string, FluencyDimensionSection[]][]
  anchors: { overview: [id: string, label: string]; reflection: string | null; section: (key: string) => string }
}) {
  const state = cardsState(debrief)
  const topTip = state === "ready" ? findTopTip(groups.flatMap(([, sections]) => sections)) : null
  const adaptive = debrief.adaptive_flexibility_v3 ?? null
  const links: [string, string][] = [
    ...(hasOverallScore(debrief.fluency_sections) ? [anchors.overview] : []),
    ...groups.flatMap(([, sections]) => sections.map((section): [string, string] => [anchors.section(section.key), section.label])),
    ...(adaptive ? [[anchors.section(ADAPTIVE_FLEXIBILITY_KEY), ADAPTIVE_FLEXIBILITY_LABEL] as [string, string]] : []),
    ...(anchors.reflection ? [[anchors.reflection, "Reflect"] as [string, string]] : []),
  ]
  return (
    <>
      <nav aria-label="Report sections" className="flex flex-wrap gap-1.5">
        {links.map(([id, label]) => (
          <a key={id} href={`#${id}`} className={navLinkClass}>
            {label}
          </a>
        ))}
      </nav>
      {groups.map(([label, sections]) =>
        sections.length > 0 ? (
          <div key={label} className="flex flex-col gap-3">
            <p className="mt-1 text-[11px] uppercase tracking-[0.14em] text-[var(--color-body)]">{label}</p>
            {sections.map((section) => (
              <StepsDimensionCard
                key={section.key}
                section={section}
                anchorId={anchors.section(section.key)}
                lines={state}
                topTipLineIndex={topTip?.sectionKey === section.key ? topTip.lineIndex : null}
              />
            ))}
          </div>
        ) : null,
      )}
      {adaptive ? (
        <StepsAdaptiveFlexibilityCard anchorId={anchors.section(ADAPTIVE_FLEXIBILITY_KEY)} debrief={debrief} adaptive={adaptive} />
      ) : null}
      <FeedbackChatDrawer placement="report" />
    </>
  )
}
