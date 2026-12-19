import { type ReactNode } from "react"
import { LockIcon } from "lucide-react"

import { DecisionMarker } from "@/components/portal/decision-marker"
import { DECISION } from "@/components/portal/decisions"
import type { AverageScore, Hideable, MedianTime } from "@/components/portal/dashboard-types"
import { formatCount, formatPercent, formatScore } from "@/components/portal/portal-format"
import { ScoreChange } from "@/components/portal/portal-page"
import { cn } from "@/lib/utils"

export interface StatStripProps {
  invited: number
  batchCount: number
  enteredInRange: number
  enteredAllTime: number
  completedAllTime: number
  completedInRange: number
  medianTime: MedianTime
  /** Null when the scenario scores fewer than all four skills: there is no overall score. */
  averageScore: AverageScore | null
  /** Smallest group whose numbers are shown (the suppression threshold). */
  minGroupSize: number
  /** Sessions whose score is retired (L541): in the counts, left out of every score. */
  retiredScoreExcluded: number
}

// Five columns (four without Average score); 3 below 1100 px and 2 below
// 760 px, with the rule pattern of the mock at each width.
const STAT_CELL = [
  "min-w-0 border-[var(--color-border-default)] px-5 py-[18px]",
  "min-[1101px]:border-r min-[1101px]:first:pl-0 min-[1101px]:last:border-r-0",
  "min-[761px]:max-[1100px]:border-r min-[761px]:max-[1100px]:[&:nth-child(3n)]:border-r-0 min-[761px]:max-[1100px]:[&:nth-child(3n+1)]:pl-0 min-[761px]:max-[1100px]:[&:nth-child(-n+3)]:border-b",
  "max-[760px]:border-r max-[760px]:border-b max-[760px]:p-3.5 max-[760px]:even:border-r-0 max-[760px]:odd:pl-0 max-[760px]:last:border-b-0 max-[760px]:[&:nth-child(odd):nth-last-child(2)]:border-b-0",
].join(" ")

function Stat({ label, tip, value, sub }: { label: string; tip?: string; value: ReactNode; sub: ReactNode }) {
  return (
    <div className={STAT_CELL}>
      <div className="flex items-center text-portal-small text-[var(--color-body)]">
        {label}
        {tip ? <DecisionMarker tip={tip} /> : null}
      </div>
      <div className="mt-2 flex min-h-[33px] items-center text-portal-stat whitespace-nowrap tabular-nums text-[var(--color-heading)]">
        {value}
      </div>
      <div className="mt-1.5 text-portal-small tabular-nums text-[var(--color-body)]">{sub}</div>
    </div>
  )
}

function HiddenStat({ children }: { children: ReactNode }) {
  return (
    <span className="inline-flex items-center gap-2 text-portal-body font-normal tracking-normal whitespace-normal text-[var(--color-body)]">
      {children}
    </span>
  )
}

function ScoreValue({ value }: { value: Hideable }) {
  if (value === "hidden") {
    return (
      <span role="img" aria-label="Hidden" className="inline-flex text-[var(--color-body)]">
        <LockIcon aria-hidden="true" className="size-[22px]" />
      </span>
    )
  }
  return <>{formatScore(value)}</>
}

function retiredScoreNotice(count: number): string | null {
  if (count <= 0) return null
  return count === 1
    ? "Old score hidden: 1 session."
    : `Old score hidden: ${formatCount(count)} sessions.`
}

function peopleScored(count: number): string {
  return count === 1 ? "1 person scored" : `${formatCount(count)} people scored`
}

function AverageScoreStat({
  averageScore,
  minGroupSize,
  retiredScoreExcluded,
}: Pick<StatStripProps, "minGroupSize" | "retiredScoreExcluded"> & { averageScore: AverageScore }) {
  let scoreValue: ReactNode
  let scoreSub: ReactNode
  if (averageScore.kind === "mixed") {
    scoreValue = <HiddenStat>Select a scenario</HiddenStat>
    scoreSub = `${averageScore.scenarioCount} scenarios`
  } else if (averageScore.kind === "one_task") {
    scoreValue = <ScoreValue value={averageScore.score} />
    scoreSub = peopleScored(averageScore.scoredCount)
  } else {
    scoreValue = (
      <>
        <ScoreValue value={averageScore.task1} />
        <span aria-hidden="true" className="mx-2 text-[22px] font-normal text-[var(--color-body)]">
          →
        </span>
        <span className="sr-only"> to </span>
        <ScoreValue value={averageScore.task2} />
      </>
    )
    scoreSub = (
      <>
        Task 1 → Task 2 ·{" "}
        {averageScore.change === "hidden" ? (
          // The backend can also hide a group that clears the minimum (to protect a smaller one).
          averageScore.bothCount < minGroupSize
            ? `${averageScore.bothCount} of ${minGroupSize} with both`
            : `${averageScore.bothCount} with both`
        ) : (
          <ScoreChange value={averageScore.change} />
        )}
      </>
    )
  }

  const retiredNotice = retiredScoreNotice(retiredScoreExcluded)
  return (
    <Stat
      label="Average score"
      tip={averageScore.kind === "mixed" ? DECISION.mixed : DECISION.t1pop}
      value={scoreValue}
      sub={
        <>
          {scoreSub}
          {retiredNotice ? <span className="mt-1 block">{retiredNotice}</span> : null}
        </>
      }
    />
  )
}

export function StatStrip({
  invited,
  batchCount,
  enteredInRange,
  enteredAllTime,
  completedAllTime,
  completedInRange,
  medianTime,
  averageScore,
  minGroupSize,
  retiredScoreExcluded,
}: StatStripProps) {
  // Without the Average score cell, the retired-score notice (L541) sits under the strip's cells.
  const retiredNotice = averageScore ? null : retiredScoreNotice(retiredScoreExcluded)
  return (
    <div className="border-y border-[var(--color-border-default)]">
      <div
        className={cn(
          "grid max-[1100px]:grid-cols-3 max-[760px]:grid-cols-2",
          averageScore ? "grid-cols-5" : "grid-cols-4",
        )}
      >
        <Stat
          label="Invited"
          value={formatCount(invited)}
          sub={`${batchCount} upload batch${batchCount === 1 ? "" : "es"}`}
        />
        <Stat
          label="Entered workspace"
          value={formatCount(enteredInRange)}
          sub={`${formatPercent(enteredAllTime, invited)} of invited, all time`}
        />
        <Stat
          label="Completion rate"
          tip="Open: completion rate over invited (shown) or over entered."
          value={formatPercent(completedAllTime, invited)}
          sub={`${formatCount(completedAllTime)} of ${formatCount(invited)} invited`}
        />
        <Stat
          label="Median time"
          value={
            medianTime === "hidden" ? (
              <HiddenStat>
                <LockIcon aria-hidden="true" className="size-4" />
                Hidden
              </HiddenStat>
            ) : (
              <>
                {medianTime.minutes}
                <small className="ml-1 text-portal-small font-normal tracking-normal text-[var(--color-body)]">min</small>
              </>
            )
          }
          sub={
            medianTime === "hidden"
              ? completedInRange < minGroupSize
                ? `${completedInRange} of ${minGroupSize} completed`
                : `${completedInRange} completed · a week under 5`
              : `middle half ${medianTime.lowerQuartile}–${medianTime.upperQuartile} min`
          }
        />
        {averageScore ? (
          <AverageScoreStat
            averageScore={averageScore}
            minGroupSize={minGroupSize}
            retiredScoreExcluded={retiredScoreExcluded}
          />
        ) : null}
      </div>
      {retiredNotice ? (
        <p className="pb-[18px] text-portal-small tabular-nums text-[var(--color-body)]">{retiredNotice}</p>
      ) : null}
    </div>
  )
}
